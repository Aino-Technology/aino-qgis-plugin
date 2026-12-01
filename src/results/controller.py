import copy
from pathlib import Path

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal

from src.project_sync.managed import watch_managed_output
from src.project_sync.recovery import RecoveryJournal, project_identity

from .download import ResultDownloader
from .importer import (
    ImportJob,
    drop_empty_group,
    layer_purpose,
    retire_layer,
    set_layer_purpose,
)


def _key(layer):
    return f"{layer['dataset_id']}:{layer['version']}"


def _entry(layer, status, storage):
    return dict(
        content_hash=layer["content_hash"],
        layer_ids=[],
        status=status,
        purpose=layer_purpose(layer),
        storage=storage,
    )


def _task_state(saved, project_id):
    if saved is not None and saved.get("project_id") != project_id:
        raise ValueError("Saved result belongs to another Aino project")
    if saved is not None and "manifest_hash" not in saved:
        return saved
    state = dict(project_id=project_id, final=False, layers={})
    if saved and saved.get("status") == "complete":
        state["final"] = True
        for output in saved["outputs"]:
            layer = output["result"]
            state["layers"][_key(layer)] = _entry(
                layer, "imported", output.get("storage", [])
            )
    return state


def _record_removal(entry, removed):
    ids = entry["layer_ids"]
    if removed.isdisjoint(ids) or entry["status"] in {"retired", "removed_by_user"}:
        return False
    keep = [index for index, layer_id in enumerate(ids) if layer_id not in removed]
    if keep:
        entry["layer_ids"] = [ids[index] for index in keep]
        entry["storage"] = [entry["storage"][index] for index in keep]
    else:
        entry["status"] = "removed_by_user"
    return True


class ResultController(QObject):
    status = pyqtSignal(str)
    changed = pyqtSignal(dict)
    layers_imported = pyqtSignal(list)
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, api, journal=None, project=None, parent=None):
        super().__init__(parent)
        self.api = api
        self.journal = journal or RecoveryJournal()
        self.project = project if project is not None else QgsProject.instance()
        self.downloader = ResultDownloader(api, self)
        self.generation = 0
        self.active = False
        self.job = None
        self.entry = None
        self.retiring_ids = set()
        self.reported_hash_conflicts = set()
        self.closed = False
        self.identity = self.account = None
        self.clearing = False
        self.project.aboutToBeCleared.connect(self._before_clear)
        self.project.cleared.connect(self._cleared)
        self.project.layersRemoved.connect(self._layers_removed)
        self.project.layersAdded.connect(self._watch_layers)
        self._watch_layers(list(self.project.mapLayers().values()))
        api.session.account_changed.connect(self._account_changed)

    def _watch_layers(self, layers):
        for layer in layers:
            watch_managed_output(layer)

    def _before_clear(self):
        self.clearing = True
        self.pause()

    def _cleared(self):
        self.clearing = False

    def _layers_removed(self, layer_ids):
        if self.closed or self.clearing:
            return
        removed = set(layer_ids) - self.retiring_ids
        if not removed:
            return
        try:
            account = self.api.session.account_id
            identity = project_identity(self.project, create=False)
            if not identity or not account:
                return
            if (identity, account) == (self.identity, self.account):
                imports = self.imports
            else:
                imports = (self.journal.load(identity, account) or {}).get(
                    "imports"
                ) or {}
            changed = False
            restart_import = False
            for task in imports.get("tasks", {}).values():
                for entry in task.get("layers", {}).values():
                    if not _record_removal(entry, removed):
                        continue
                    changed = True
                    if entry is self.entry and self.active:
                        restart_import = True
            if changed:
                self.journal.update_sections(identity, account, imports=imports)
            if restart_import:
                self.pause()
                self.start(self.manifest, self.project_id, self.reference)
        except (ValueError, OSError) as error:
            self.failed.emit(str(error))

    def start(self, manifest, project_id, reference):
        if self.closed:
            return
        identity = project_identity(self.project, create=False)
        account = self.api.session.account_id
        if (
            not identity
            or not account
            or type(project_id) is not int
            or project_id <= 0
        ):
            raise ValueError(
                "An authenticated linked project is required for output import"
            )
        task_id = manifest["task_id"]
        same_task = self.active and (
            self.identity,
            self.account,
            self.project_id,
            self.task_id,
        ) == (identity, account, project_id, task_id)
        if same_task and self.manifest == manifest:
            return
        imports = (
            self.imports
            if same_task
            else ((self.journal.load(identity, account) or {}).get("imports") or {})
        )
        tasks = imports.setdefault("tasks", {})
        state = _task_state(tasks.get(task_id), project_id)
        if state["final"] and not manifest.get("final", True):
            if "manifest_hash" in tasks[task_id]:
                tasks[task_id] = state
                self.journal.update_sections(identity, account, imports=imports)
            return

        manifest = copy.deepcopy(manifest)
        results = {_key(layer): layer for layer in manifest["layers"]}
        current = (
            results.get(_key(self.layer))
            if same_task and self.entry is not None
            else None
        )
        keep_in_flight = (
            current is not None
            and current["content_hash"] == self.layer["content_hash"]
        )
        if not keep_in_flight:
            self.pause()
        self.identity, self.account = identity, account
        self.project_id, self.reference = project_id, reference
        self.task_id = task_id
        self.manifest = manifest
        self.imports = imports
        self.state = tasks[task_id] = state
        self.state["final"] = manifest.get("final", True)
        self.results = results
        self.errors = []
        self.hash_conflicts = {}
        self.active = True
        generation = self.generation
        try:
            pending = self._reconcile(generation)
            if self._valid(generation):
                self.pending = iter(pending)
                self._save()
                if not keep_in_flight:
                    self._next(generation)
        except Exception as error:
            self._failure(str(error))

    def _reconcile(self, generation):
        entries = self.state["layers"]
        for key, entry in entries.items():
            if not self._valid(generation):
                return []
            if entry["status"] in {"removed_by_user", "retired"}:
                continue
            ids = entry["layer_ids"]
            if key not in self.results:
                # Removing a retired layer emits the same signal as a user's removal.
                retained = []
                for layer_id in ids:
                    if not self._valid(generation):
                        return []
                    self.retiring_ids.add(layer_id)
                    try:
                        if not retire_layer(self.project, layer_id):
                            retained.append(layer_id)
                    finally:
                        self.retiring_ids.discard(layer_id)
                entry["layer_ids"] = retained
                entry["status"] = "retired"

        pending = []
        for key, layer in self.results.items():
            if not self._valid(generation):
                break
            # Pin the hash before dispatch. An interrupted registration is retryable.
            entry = entries.setdefault(key, _entry(layer, "failed", []))
            if entry is self.entry or entry["status"] in {"retired", "removed_by_user"}:
                continue
            if entry["content_hash"] != layer["content_hash"]:
                entry["status"] = "failed"
                self.hash_conflicts[self.identity, self.account, self.task_id, key] = (
                    f"{layer['name']}: saved output content hash changed"
                )
                continue
            ids = entry["layer_ids"]
            if (entry["status"] == "failed" and not ids) or any(
                self.project.mapLayer(layer_id) is None for layer_id in ids
            ):
                pending.append(key)
                continue
            if self.state["final"]:
                self._finalize_purpose(entry, layer, generation)
            else:
                entry["status"] = "imported"
        return pending

    def _finalize_purpose(self, entry, layer, generation):
        purpose = layer_purpose(layer)
        try:
            for layer_id in entry["layer_ids"]:
                if not self._valid(generation):
                    return
                set_layer_purpose(self.project, layer_id, purpose)
            entry.update(status="imported", purpose=purpose)
        except Exception as error:
            entry["status"] = "failed"
            self.errors.append(str(error))

    def _present(self, status, **extra):
        entries = self.state["layers"]
        self.presentation = dict(
            status=status,
            task_id=self.task_id,
            imported_names=[
                layer["name"]
                for key, layer in self.results.items()
                if key in entries
                and any(
                    self.project.mapLayer(layer_id)
                    for layer_id in entries[key]["layer_ids"]
                )
            ],
            **extra,
        )
        self.changed.emit(copy.deepcopy(self.presentation))

    def _valid(self, generation):
        return (
            self.active
            and generation == self.generation
            and self.account == self.api.session.account_id
            and self.identity == project_identity(self.project, create=False)
        )

    def _save(self):
        self.journal.update_sections(self.identity, self.account, imports=self.imports)

    def _next(self, generation):
        if not self._valid(generation):
            return
        key = next(
            (
                key
                for key in self.pending
                if self.state["layers"][key]["status"] != "removed_by_user"
            ),
            None,
        )
        if key is None:
            try:
                self._finish(generation)
            except Exception as error:
                self._failure(str(error))
            return
        self.layer = dict(
            self.results[key],
            account_id=self.account,
            client_project_id=self.identity,
            project_id=self.project_id,
            task_id=self.task_id,
        )
        self.entry = self.state["layers"][key]
        storage = self.entry["storage"]
        if storage and all(Path(part["path"]).is_file() for part in storage):
            self._import_storage(generation)
            return
        self._present("downloading")
        if self._valid(generation):
            try:
                self.downloader.download_results(
                    self.task_id,
                    dict(self.manifest, layers=[self.layer]),
                    str(self.journal.directory / "results"),
                    lambda outputs, error: self._downloaded(outputs, error, generation),
                )
            except (ValueError, OSError) as error:
                self._layer_failed(str(error), generation)

    def _downloaded(self, outputs, error, generation):
        if not self._valid(generation):
            return
        if error:
            self._layer_failed(error, generation)
            return
        try:
            storage = outputs[0]["storage"]
            if self.entry["layer_ids"]:
                # A user may have removed individual geometry parts before recovery.
                downloaded = {part["part_id"]: part for part in storage}
                wanted = [part["part_id"] for part in self.entry["storage"]]
                if any(part_id not in downloaded for part_id in wanted):
                    self._layer_failed(
                        "Recovered output is missing a geometry part", generation
                    )
                    return
                storage = [downloaded[part_id] for part_id in wanted]
            self.entry["storage"] = storage
            # Until registration succeeds, recovery retries from the prepared files.
            self._save()
        except Exception as error:
            self._failure(str(error))
            return
        self._import_storage(generation)

    def _import_storage(self, generation):
        self._present("importing")
        if not self._valid(generation):
            return
        try:
            self.job = ImportJob(
                self.project,
                self.layer,
                self.entry["storage"],
                self.reference,
                self,
                valid=lambda: self._valid(generation),
            )
            self.job.finished.connect(lambda ids: self._imported(ids, generation))
            self.job.failed.connect(lambda error: self._layer_failed(error, generation))
            self.job.start()
        except Exception as error:
            self._layer_failed(str(error), generation)

    def _imported(self, ids, generation):
        if self._valid(generation):
            self.entry.update(
                status="imported", layer_ids=ids, purpose=layer_purpose(self.layer)
            )
            current = self.results[_key(self.layer)]
            if self.state["final"] and layer_purpose(current) != self.entry["purpose"]:
                self._finalize_purpose(self.entry, current, generation)
            if self._valid(generation):
                self._advance(generation)

    def _layer_failed(self, message, generation):
        if self._valid(generation):
            self.entry["status"] = "failed"
            self.errors.append(message)
            self._advance(generation)

    def _advance(self, generation):
        self.entry = None
        if self.job is not None:
            self.job.deleteLater()
            self.job = None
        try:
            self._save()
        except Exception as error:
            self._failure(str(error))
            return
        QTimer.singleShot(0, lambda: self._next(generation))

    def _finish(self, generation):
        final = self.state["final"]
        if final:
            drop_empty_group(self.project, "pending")
        entries = self.state["layers"]
        warnings = [
            warning
            for layer in self.results.values()
            for warning in layer.get("style_warnings", [])
        ]
        warnings.extend(
            warning
            for key in self.results
            for part in entries[key]["storage"]
            for warning in part.get("warnings", [])
        )
        skipped = [item["name"] for item in self.manifest.get("skipped", [])]
        self.errors.extend(
            message
            for key, message in self.hash_conflicts.items()
            if final or key not in self.reported_hash_conflicts
        )
        self.reported_hash_conflicts = set(self.hash_conflicts)
        if self.errors:
            self._failure("\n".join(self.errors), skipped=skipped, warnings=warnings)
            return
        ids = [
            layer_id
            for key in self.results
            for layer_id in entries[key]["layer_ids"]
            if self.project.mapLayer(layer_id)
        ]
        self.active = False
        self._present(
            "complete" if final else "streaming", skipped=skipped, warnings=warnings
        )
        if generation == self.generation:
            self.layers_imported.emit(ids)
        if final and generation == self.generation:
            self.completed.emit(ids)

    def _failure(self, message, **extra):
        self.pause()
        self._present("failed", diagnostic={"code": "import_failed"}, **extra)
        self.failed.emit(message)

    def _account_changed(self, previous, current):
        self.pause()

    def pause(self, *args):
        self.entry = None
        self.generation += 1
        self.active = False
        self.downloader.abort()
        if self.job is not None:
            self.job.cancel()
            self.job.deleteLater()
            self.job = None

    def close(self):
        self.closed = True
        self.pause()
        self.downloader.close()
        for signal, slot in (
            (self.project.aboutToBeCleared, self._before_clear),
            (self.project.cleared, self._cleared),
            (self.project.layersRemoved, self._layers_removed),
            (self.project.layersAdded, self._watch_layers),
            (self.api.session.account_changed, self._account_changed),
        ):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
