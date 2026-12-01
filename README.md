# Aino for QGIS — AI agent for site analysis and GIS

Describe what you need in plain words. Aino finds the data, runs the spatial
analysis and adds editable result layers to the QGIS project you have open.
No GIS scripting needed.

> Every planning decision, backed by spatial evidence.

## Who it is for

Architects, urban planners, real estate developers and GIS analysts who need
site analysis, site screening or a quick feasibility check without hunting for
datasets and chaining geoprocessing tools by hand.

Used by teams at Gensler, Populous, Acciona, Studio Egret West, Studio
Bereikbaar and Arco.

## What a run looks like

1. Type a request, for example *"parks in Barcelona"* or *"best sites for a café
   within 1 km of Sagrada Família"*.
2. Pick the analysis area: from your request, the current map view, selected
   polygons, or a point and radius. Optionally include your own vector layers.
3. Press **Run analysis**. Aino resolves the area, asks if something is unclear,
   shows its plan and runs it step by step.
4. Results appear as editable GeoPackage layers, with a short report.
   **Open in Aino** continues the same project in the web app.

## Data sources

OpenStreetMap, Overture Maps, Kontur population, Microsoft Planetary Computer
building footprints, US Census and more. Premium sources such as Google Maps
Platform, Regrid parcels and RentCast ask for confirmation before they use
credits.

## Pricing

Aino works with credits. One account and one credit balance cover QGIS, the
Aino web app, Parcela and Claude.

- **Starter pack**: 40 credits for $8, which comes off your first plan.
- **Pro**: from $24 per month. Teams and Enterprise plans are available.
- A simple analysis uses about 20 credits; a full feasibility study more.

Current plans and prices: https://www.aino.world/pricing

## Install

In QGIS: *Plugins → Manage and Install Plugins*, search **Aino**, install.
After an update, restart QGIS.

Requires an Aino account, an internet connection, QGIS 3.44.15 or later and
GDAL 3.7 or later.

## Data & privacy

The plugin talks only to `api.aino.world` over HTTPS, and to the storage
addresses that API issues for uploads and downloads.

**What is sent**

- your request text and the answers you give to Aino's questions;
- the analysis area (a boundary or a point and radius, in WGS 84);
- the QGIS project title, to name the linked Aino project;
- **only the vector layers you select** under *Include map layers*: all of their
  features, attributes, geometries and a simplified copy of their styles,
  including unsaved edits.

**What is not sent**

- layers you did not select, raster layers, and your `.qgs`/`.qgz` project file;
- your password after sign-in: the access token is kept in memory for the
  session and is never written to disk.

**On your computer** the plugin keeps a small recovery file per project and
account, so interrupted runs can resume. It contains no password, token or
upload address. Results are saved as GeoPackage files.

**On Aino's side**: servers are primarily in the European Union (Frankfurt,
Germany); some processing may happen in other jurisdictions. Project data is
not used to train or fine-tune AI models. Account and project data are deleted
within 30 days of a deletion request. See the
[Data Security and Privacy page](https://www.aino.world/data-security-and-privacy),
the [Privacy Policy](https://www.aino.world/tos/privacy-policy) and the
[Terms of Service](https://www.aino.world/tos/terms-of-service).

Answers come from AI models and can be wrong. Review the results before you rely
on them.

## Help

- Guides: https://ainoworld.gitbook.io/aino-docs
- Book a demo call: https://calendly.com/alex-aino/aino-demo-call
- Bugs and requests: https://github.com/Aino-Technology/aino-qgis-plugin/issues
- Security issues: see [SECURITY.md](SECURITY.md)

## License

The plugin is licensed under GPL-2.0-or-later (see [LICENSE](LICENSE)).
The Aino service, its data catalogue and the Aino name and logo are not covered
by this license.
