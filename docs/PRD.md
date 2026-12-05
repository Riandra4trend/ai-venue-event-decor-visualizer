# PRD 5: AI Venue & Event Decor Visualizer (Wedding and more)

Oct 4, 2026 · @Binabola

## Overview

The Decor Visualizer lets a decorator point a phone or camera at a real venue and see it dressed in a chosen theme (all-red roses, white-and-gold drapery, rustic greenery) in seconds. The team compares options A, B and C with the client, and the chosen option becomes a quote and a setup plan. It reuses the venue twin from PRD 2 when one exists, so decor can also be placed in 3D at real size.

### Who it serves

| Client segment | What they want to preview | Example request |
| --- | --- | --- |
| Wedding decorator | Pelaminan / backdrop, aisle, entrance gate, centerpieces, ceiling florals, lighting | "Show this ballroom with red roses on the pelaminan and a white aisle" |
| Couple and family (via decorator or wedding organizer) | Whole-venue mood; compare concepts | "Rustic vs traditional Javanese vs modern minimalist" |
| Hotel / venue sales | Their own room dressed for packages | "Our ballroom for 500 guests in a gold theme" |
| Event organizer / corporate events | Stage, brand colors, booths, seating | "Product launch stage in brand blue" |
| Interior designer / property staging | Wall colors, furniture, lighting | "This living room in warm Japandi style" |
| Retail and café visual merchandising | Seasonal decor for windows and entrances | "Store entrance dressed for Lebaran" |
| Exhibition booth builder | Booth design inside the real hall | "Our 6 × 9 m booth at the hall corner" |

### Goals

| Goal | Target at end of pilot |
| --- | --- |
| Fast first preview | Themed preview ≤20 s after a photo is taken |
| Looks like the real venue | ≥90% of previews rated "this is our venue" by decorators (walls, windows, ceiling unchanged outside edited areas) |
| Looks like what the vendor can deliver | ≥80% of catalog-mode previews rated "we can build this" by the decorator |
| Faster proposals | Concept proposal prepared in ≤2 hours instead of days |
| Fewer revisions | -40% revision rounds per booking |
| More bookings | +20% proposal-to-booking conversion for pilot decorators |
| Accurate quotes | Bill-of-materials quantities within ±10% of what is actually used |

Non-goals for MVP: guaranteeing the exact final look (every image is labeled "AI preview"), marketing video production, payments and e-commerce.

### Personas

| Persona | Main need | Key screens |
| --- | --- | --- |
| Decor designer | Try many themes on the real venue quickly; keep it buildable | Theme studio, catalog, options compare |
| Decorator owner / sales | Win the booking; quote fast and correctly | Proposal, quote, client link |
| Couple and family | Understand and choose; give feedback easily | Client share page, voting, comments |
| Venue sales manager | Show dressed versions of their own rooms | Venue gallery, package presets |
| Event organizer | Coordinate decor with layout, stage and brand | Theme studio + PRD 2 layout |
| Setup crew lead | Know exactly what goes where on the day | Setup guide with photos and positions |

Conventions: requirement IDs DV-FR-xx; P0 = MVP must-have, P1 = next release, P2 = later; money in IDR; Indonesian and English UI.

## How it works

A decorator photographs the venue (or opens its PRD 2 twin, or points the phone camera at it), describes the theme, and gets previews in three ways; the client's feedback loops back into the brief until one option is approved.

[diagram: Decor preview flow · 5 steps, 1 client loop: capture → understand space → theme brief → preview (photo / 3D / live camera) → options A/B/C with client; client feedback loops back to the brief until approval → quote + setup plan]

Photo restyle is the MVP; 3D placement and live camera arrive in P1, once the catalog has 3D items and the venue has a twin.

## Functional requirements

### A. Venue capture

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-01 | Guided photo shot list per event type (wedding: entrance, aisle, pelaminan / stage, ceiling, guest tables, photo booth); upload from gallery also accepted | P0 |
| DV-FR-02 | Venue library: a venue captured once (for example a hotel ballroom) can be reused across events and, with permission, by other decorators | P0 |
| DV-FR-03 | People in photos are masked or blurred before any processing; empty-venue capture is recommended in the guide | P0 |
| DV-FR-04 | Import the venue's 3D twin from PRD 2 when one exists | P1 |
| DV-FR-05 | Video walkthrough → twin through the PRD 2 pipeline | P1 |

### B. Space understanding

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-10 | Auto-segment decor-relevant regions: walls, ceiling, floor / carpet, stage or pelaminan area, backdrop, aisle, entrance, tables, chairs, pillars, windows, doors | P0 |
| DV-FR-11 | Editable masks: brush, lasso and "select similar" to fix or add regions | P0 |
| DV-FR-12 | Depth and approximate scale per photo, so decor is generated at a plausible size; approximate area sizes shown (for example stage 8 × 4 m) | P0 |
| DV-FR-13 | Gemini names zones in decor language (pelaminan, aisle, VIP table, gate) and suggests where decor usually goes | P0 |

### C. Theme studio

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-20 | Theme presets: white and gold classic, red romance, rustic greenery, modern minimalist, boho, garden party, regional adat styles (Jawa, Sunda, Minang, Batak, Bali, Betawi, Bugis), Chinese sangjit red and gold, corporate brand colors | P0 |
| DV-FR-21 | Free-text brief in Indonesian or English ("tema merah, banyak mawar, nuansa Jawa modern") converted by Gemini into a structured design brief: palette, flower types, materials, elements per zone | P0 |
| DV-FR-22 | Palette picker with hex codes, applied to florals, drapery, linens and lighting | P0 |
| DV-FR-23 | Element controls per zone: flowers (type, color, density), ceiling drapery, lighting (warm or cool, uplights, chandeliers, fairy lights), backdrop style, aisle runner, table linens, centerpieces, chair style, entrance gate, signage | P0 |
| DV-FR-24 | Region edit: brush an area and describe the change ("add a red rose arch here", "make the carpet white") | P0 |
| DV-FR-25 | Instant recolor without regeneration: change the color of segmented fabric, walls or carpet in under 1 second | P0 |
| DV-FR-26 | Mood and lighting: day ceremony vs evening reception, uplight color | P1 |
| DV-FR-27 | Inspiration image upload: extract palette and element cues from a reference photo and apply them as style hints | P1 |

### D. Decor catalog (the vendor's own items)

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-30 | Catalog items with photos from several angles, category, dimensions, available colors, unit price, rental or sale, stock quantity | P0 |
| DV-FR-31 | Catalog mode (default): previews use only catalog items, passed as reference images, so the result matches what the vendor can build; inspiration mode allows free generation and is labeled as such | P0 |
| DV-FR-32 | Package templates (for example "Paket Silver, 300 tamu") with item lists and quantities | P1 |
| DV-FR-33 | 3D versions of key items (arch, backdrop, chandelier, table set) from vendor glTF files or generated from item photos, for real-size placement in 3D and AR | P1 |

### E. Preview modes

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-40 | Photo preview: themed version of each venue photo in ≤20 s, up to 4 variations per request | P0 |
| DV-FR-41 | Before/after slider; zoom into details with 2× upscaling | P0 |
| DV-FR-42 | 3D preview: catalog items placed at real size in the PRD 2 twin; orbit, zoom, walk; item counts update live | P1 |
| DV-FR-43 | Live camera recolor: point the phone at the venue and see drapes, walls or carpet in the chosen colors at ≥15 fps | P1 |
| DV-FR-44 | Live AR placement: put 3D catalog items (arch, backdrop, flower stands) into the camera view at real scale and walk around them | P1 |
| DV-FR-45 | Near-live AI restyle of the camera stream at ≥2 fps for an instant "look" demo | P2 |
| DV-FR-46 | Short animated walkthrough video of the decorated venue | P2 |

### F. Options A, B, C and client collaboration

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-50 | Save options with name, theme and images per area; compare 2–4 options side by side per area | P0 |
| DV-FR-51 | Client share link without login: view options, vote, and comment on a spot in an image ("bunganya lebih banyak di sini") | P0 |
| DV-FR-52 | Each change request becomes a new version; history kept | P0 |
| DV-FR-53 | Multiple voters per event (couple, parents, organizer) with a vote summary | P1 |
| DV-FR-54 | Client favorites board across options | P1 |

### G. Quote, bill of materials and setup

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-60 | Bill of materials from the approved option: catalog items × quantities (per-table items × number of tables from guest count or the PRD 2 layout) | P0 |
| DV-FR-61 | Quote with prices, package discounts and tax; PDF proposal with the preview images; Gemini drafts the proposal text | P0 |
| DV-FR-62 | Quantities from measurements: ceiling drape meters from ceiling area, aisle runner length, stems per arrangement | P1 |
| DV-FR-63 | Setup guide for the crew: per area, the approved preview, item list and positions; event-day checklist with photo confirmation | P1 |
| DV-FR-64 | Inventory availability check against other bookings on the same date | P2 |

### H. Trust and safety

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-70 | Every generated image labeled "AI preview" | P0 |
| DV-FR-71 | Structure check: pixels outside the edited regions are compared with the original photo; images where walls, windows or ceiling changed beyond a threshold are regenerated | P0 |
| DV-FR-72 | No generation or editing of real people's faces | P0 |
| DV-FR-73 | Content credentials (C2PA) embedded in exported images | P1 |
| DV-FR-74 | Venue photo ownership and reuse permission recorded per venue | P0 |

### I. Decor photo → design asset

A vendor photographs a real decor item (arch, flower stand, centerpiece, backdrop panel, chair) and it becomes a reusable design asset: a cut-out for photo previews, a 3D model at real size for 3D and AR, and structured attributes for search and quotes.

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-80 | Capture an item with 1–8 photos from the phone browser, guided: front, both sides, back, top | P0 |
| DV-FR-81 | Background removal and cleanup → transparent cut-out, used as the reference image when the item is placed in photo previews | P0 |
| DV-FR-82 | Real size: enter one known dimension (for example height 2.2 m) or measure with phone AR; the other dimensions scale from it | P0 |
| DV-FR-83 | Auto attributes: category, main colors (hex), flower types, materials, style tags and suitable zones (aisle, pelaminan, table), proposed by Gemini and confirmed by the vendor | P0 |
| DV-FR-84 | 3D model from the photos: textured GLB at real scale, plus USDZ for iPhone; vendor can accept, retry or upload their own model | P1 |
| DV-FR-85 | Variants without re-shooting: recolor or swap flowers (white → red roses) to create catalog variants, each with its own price and stock | P1 |
| DV-FR-86 | Inspiration to concept: a photo of decor seen elsewhere becomes a "concept" item with extracted attributes and estimated materials, until the vendor builds a real sample | P1 |
| DV-FR-87 | Ownership: every asset records who captured it and its usage rights; concept items from other people's photos never appear as the vendor's portfolio | P0 |

### J. Venue workspaces per client

A decor vendor works with many venues and many clients, so everything is saved in a clear hierarchy: vendor → venues and clients → events (client + venue + date) → scenes (options A, B, C) → placed items.

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-90 | Venue library per vendor: photos, PRD 2 twin if any, measured areas, alignment markers and notes (load-in rules, ceiling hooks, power points) | P0 |
| DV-FR-91 | Clients and events: an event links a client, a venue and a date; one venue serves many events | P0 |
| DV-FR-92 | Saved scenes per event: every placed item's position, rotation, size and variant, with versions and full history | P0 |
| DV-FR-93 | Templates: save a scene as a template ("Red romance: Ballroom Melati") and apply it to another venue, re-fitted to that venue's size | P0 |
| DV-FR-94 | Access control: clients see only their own events; vendor roles (owner, designer, sales, crew); a venue owner (hotel) can share its venue with chosen vendors | P0 |
| DV-FR-95 | Venue owners publish an official venue twin and markers that approved vendors reuse | P1 |
| DV-FR-96 | Search across venues, clients and events; calendar view of events per venue | P1 |

### K. Persistent AR scenes at the venue

A scene is saved in the venue's own coordinates, so it "stays" in the room. Anyone who opens the event link on a phone or tablet inside the venue points the camera, the device aligns itself to the venue, and the saved decor appears in place at real size; several people can look at the same time, and remote viewers see the same scene in 3D or VR.

Browser reality shapes the design: Android Chrome supports WebXR AR, but iPhone Safari still exposes no handheld WebXR AR as of June 2026 (XRDoctors). The iPhone path therefore uses in-browser camera tracking of a printed venue marker, AR Quick Look for single items, and later an optional ARKit viewer.

| ID | Requirement | Priority |
| --- | --- | --- |
| DV-FR-100 | Each venue has one coordinate frame (from the PRD 2 twin, or from its marker if there is no twin); scenes store item poses in that frame | P0 |
| DV-FR-101 | Web AR viewer: open the event link or scan the venue QR → camera opens → align → saved decor appears in place at real size; no app install on Android | P0 |
| DV-FR-102 | Alignment: printed venue marker at a registered spot (primary) or tap two known points (fallback); alignment-quality indicator and re-align button | P0 |
| DV-FR-103 | iPhone: marker-anchored viewing in Safari with in-browser camera tracking; single-item AR via AR Quick Look (USDZ) | P0 |
| DV-FR-104 | Place and edit in AR: users with edit rights add catalog items, move, rotate, resize and snap them to the floor; changes save to the scene | P0 |
| DV-FR-105 | Option switcher on site: flip between options A, B and C in AR; day vs evening lighting presets | P1 |
| DV-FR-106 | Multi-device live sync: designer, couple and parents on different phones see the same scene, and edits appear on every device in ≤1 s, with who-is-viewing presence | P1 |
| DV-FR-107 | Visual relocalization: the device aligns by matching a camera frame against the venue twin, no marker needed | P1 |
| DV-FR-108 | Remote view of the same scene: 3D walk-through in any browser, and VR on headsets (Quest, Vision Pro) via WebXR | P1 |
| DV-FR-109 | Realism: light estimation and contact shadows so items blend into the room | P1 |
| DV-FR-110 | Offline cache: scene and assets downloaded before the visit, since venues often have weak signal | P1 |
| DV-FR-111 | AR screenshots and short clips to share with family, watermarked "AR preview" | P1 |
| DV-FR-112 | Install-day mode: crew sees exact positions and item IDs overlaid and checks items off as placed | P2 |
| DV-FR-113 | Occlusion: people walking in front hide virtual items | P2 |
| DV-FR-114 | Native iOS App Clip or app with ARKit for full world tracking on iPhones | P2 |

[diagram: Persistent venue scenes · 1 saved scene, 3 ways to view: Android WebXR at the venue, iPhone Safari marker tracking, remote 3D/VR]

The saved scene is the single source of truth: a phone at the venue, an iPhone in Safari and a remote laptop or headset all load the same items at the same positions.

## AI stack

Image generation runs on self-hosted Apache 2.0 models, because the most popular open editors carry non-commercial licenses and Gemini's image-generation models are not on the free tier. As checked on 1 October 2026, Qwen-Image-Edit-2511 (20B), FLUX.2 [klein] 4B and Z-Image Turbo (6B) are Apache 2.0, while FLUX.1 Kontext [dev], FLUX.2 [dev], FLUX.2 [klein] 9B and Qwen-Image-2.1 are non-commercial or research-only.

### Model and tool stack

| Stage | Open-source choice | License | Role |
| --- | --- | --- | --- |
| Region segmentation | SAM 3 with text prompts ("ceiling", "carpet", "stage") + RF-DETR-Seg fine-tuned on venue elements | Check SAM 3 terms; Apache 2.0 | Editable masks per zone |
| Depth and scale | PRD 2 twin, or MapAnything monocular / Depth Anything 3 | Apache 2.0 checkpoint; check DA3 checkpoint | Plausible decor size; area dimensions |
| Instruction and region editing (default) | Qwen-Image-Edit-2511 (https://huggingface.co/Qwen/Qwen-Image-Edit-2511) | Apache 2.0 | "Add red rose arch here", recolor, restyle; fits a 24 GB GPU in fp8 |
| Catalog-reference editing and fast drafts | FLUX.2 [klein] 4B (https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) | Apache 2.0 | Multi-reference edits: the vendor's real item photos guide the result; about 8–13 GB VRAM |
| Inspiration boards | Z-Image Turbo | Apache 2.0 | Fast mood images when no venue photo exists yet |
| Not allowed in production | FLUX.1 Kontext [dev], FLUX.2 [dev] / [klein] 9B, Qwen-Image-2.1 | Non-commercial / research | Benchmarks only, unless a commercial license is bought |
| Upscaling | Real-ESRGAN | BSD-3 | 2× detail zoom |
| Live recolor | RF-DETR-Seg Nano on-device + GPU shader | Apache 2.0 | Drapes, walls, carpet recolored at ≥15 fps |
| Live AR placement | ARCore / ARKit, or WebXR + Three.js | Platform SDKs; MIT | Real-scale 3D catalog items in camera view |
| Item photos → 3D asset | Image-to-3D model with a commercial license (verify checkpoint) or vendor glTF | Depends on the chosen model | P1 3D catalog |
| Animated walkthrough | Wan 2.2 | Apache 2.0 | P2 image-to-video |
| Serving | Hugging Face diffusers behind a GPU job queue (Temporal); ComfyUI for R&D only | Apache 2.0; GPL-3.0 internal use | Production inference and prototyping |
| Quality checks | LPIPS / SSIM outside masks; SigLIP 2 similarity to catalog item | BSD-2, Apache 2.0 | Structure and catalog fidelity |
| Content credentials | C2PA open-source SDK | MIT / Apache 2.0 | P1 provenance in exports |

### Additions for decor capture and persistent AR

For photo-to-3D, TRELLIS.2 (released 16 December 2025, MIT, needs a 24 GB GPU, exports GLB with PBR textures) is the only frontier-quality open model without territory, revenue or user-count clauses; Hunyuan3D 2.x licenses exclude the EU, UK and South Korea and cap users, and SAM 3D Objects outputs Gaussian splats under the SAM License.

| Stage | Open-source choice | License | Role |
| --- | --- | --- | --- |
| Item cut-out | SAM 3 / RF-DETR-Seg | Check SAM 3 terms; Apache 2.0 | Background removal for decor photos |
| Photo → 3D asset | TRELLIS.2 (https://github.com/microsoft/TRELLIS.2) | MIT | Textured GLB from 1–8 item photos, scaled to the entered dimension |
| Alternative 3D model | Pixal3D | MIT | Pixel-aligned image-to-3D; benchmark against TRELLIS.2 |
| Not default | Hunyuan3D 2.1; SAM 3D Objects | Territory / user caps; SAM License | Evaluation only |
| Asset optimization | glTF-Transform (decimation, Draco, KTX2) | MIT | Keep each item ≤5 MB for phones |
| iPhone format | OpenUSD (USDZ export) | Modified Apache 2.0 | AR Quick Look files |
| Web AR and 3D | Three.js + WebXR (hit test, anchors) | MIT | Android AR, remote 3D, VR headsets |
| iPhone marker tracking | MindAR (image targets) | MIT | Marker-anchored scenes in Safari |
| Single-item AR | model-viewer | Apache 2.0 | Quick Look on iPhone, Scene Viewer / WebXR on Android |
| Venue markers | OpenCV ArUco / QR | Apache 2.0 | Printable alignment markers |
| Visual relocalization (P1) | hloc + LightGlue with commercially licensed features (ALIKED or DISK); not SuperPoint weights, which are non-commercial | Apache 2.0; verify feature-model licenses | Align a phone to the venue twin without a marker |
| Multi-device sync | Yjs (CRDT) over WebSocket | MIT | Live scene edits on every device |

Gemini additions: `gemini-3.8-flash` reads item photos (product photos, no personal data) to propose attributes and turns inspiration photos into concept-item attributes; in P1 it also maps spoken or typed placement requests ("two flower stands at the start of the aisle") to editor function calls.

Target: a 1024 px themed preview in ≤20 s on one 24 GB GPU; validate in the week-3 benchmark.

### Gemini usage

Gemini 3.8 Flash and 3.5 Flash-Lite are free on the free tier with per-project limits shown in AI Studio, but Gemini's current image-generation models (3.1 Flash Image, 3.1 Flash Lite Image, 3 Pro Image) are not available on the free tier. Gemini therefore plans and writes; the open models draw.

| Use in PRD 5 | Model ID | Input |
| --- | --- | --- |
| Free-text brief → structured design brief | `gemini-3.8-flash` with function calling to catalog search | Client brief, theme preset, catalog schema |
| Zone naming and decor suggestions | `gemini-3.8-flash` (image input) | Venue photo with people masked |
| Region prompts for the image editor | `gemini-3.5-flash-lite` | Design brief + zone list |
| Proposal text and client messages (ID / EN) | `gemini-3.5-flash-lite` | Approved option, BOM, quote |
| Optional "HD render" premium | Gemini image model, paid tier only | Venue photo + brief |

Prices, quantities and availability are computed from the catalog by code, never by Gemini. Free-tier content is used to improve Google's products, so photos with guests are never sent, and vendors who do not want their venue photos used that way run on the paid tier.

### Privacy and rights

- Venue and decor photos belong to the venue or vendor; reuse permission recorded per venue.
- Wedding guests and couples are not in generated images; faces are masked before processing.
- Personal data of couples (names, dates, phone numbers) handled under UU PDP (Law 27/2022); hosting in an Indonesian region.

## Delivery

### Key data entities

Vendor, Client, Venue (owner, permissions, coordinate frame), VenueMarker (pose in venue frame), VenuePhoto, Zone (mask, label, size), Twin (from PRD 2), Event (client, venue, date, guest count), Scene (event, option, version), PlacedItem (asset, variant, position, rotation, scale), DesignAsset (photos, cut-out, GLB, USDZ, real size, attributes, rights), CatalogItem (price, stock, variants), Theme, DesignBrief, Template, Package, Vote, Comment, BillOfMaterials, Quote, SetupGuide.

### Non-functional requirements

| Area | Requirement |
| --- | --- |
| Preview speed | Themed photo ≤20 s (p90); instant recolor ≤1 s |
| Decor asset | Cut-out ≤10 s; 3D asset from photos ≤5 min; each item ≤5 MB after optimization |
| On-site AR | ≥30 fps on a mid-range 2024 Android phone; scene loads ≤5 s from cache |
| Alignment accuracy | Items within ≤10 cm of their saved position up to 5 m from the marker; drift warning beyond that |
| Live sync | Edits visible on all open devices ≤1 s; ≥10 devices per scene |
| Image quality | 1024–2048 px output; 2× detail upscale |
| Concurrency | 20 simultaneous generations on the pilot GPU pool; GPU cost per preview tracked from the week-3 benchmark |
| Client experience | Share link opens in ≤3 s on 4G, no login, Indonesian and English |
| Availability | 99.5%; queued requests survive GPU restarts |

### Rollout

1. Weeks 1–3: sign 2 wedding decorators and 1 hotel venue; collect 300 venue photos and 200 catalog items; benchmark Qwen-Image-Edit-2511 and FLUX.2 [klein] 4B on decor edits; define theme presets.
2. Weeks 4–9: P0 (capture, segmentation, theme studio, catalog mode, photo preview, options with client link, quote and bill of materials, venue workspaces per client, decor photo → cut-out asset).
3. Weeks 10–13: pilot with real couples; measure "this is our venue" and "we can build this" ratings; tune masks and prompts.
4. Weeks 14–20: P1 (3D preview with the PRD 2 twin, live recolor, packages, setup guide, content credentials, photo → 3D assets with TRELLIS.2).
5. Weeks 21–28: persistent AR scenes (venue markers, Android WebXR viewer, iPhone marker tracking, on-site editing, option switcher, multi-device live sync, remote 3D/VR view).
6. Weeks 29–34: visual relocalization without markers, install-day mode, occlusion, native iOS viewer if iPhone usage demands it.

### Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Preview promises decor the vendor cannot build | Catalog mode by default; "AI preview" label; decorator approves before the client sees it |
| Venue structure gets distorted | Region masks; structure check outside masks; automatic regeneration |
| Non-commercial model sneaks into production | License register per checkpoint; only Apache/MIT/BSD weights in production |
| GPU cost too high per event | Fast 4B model for drafts, 20B editor for finals; caching; fp8 quantization |
| iPhone Safari has no WebXR AR | Marker tracking in Safari, AR Quick Look for single items, optional ARKit viewer later |
| AR drifts in large ballrooms | Several registered markers per venue; re-align prompt; relocalization against the twin (P1) |
| 3D assets from photos look rough | Vendor approves each asset; guided multi-photo capture; upload own model as fallback |
| Weak signal inside venues | Pre-download scenes and assets; compressed assets ≤5 MB each |
| Regional adat styles look wrong or generic | Presets built with reference photos reviewed by pilot decorators |
| Client expects the photo to match exactly | Show past real events beside previews; set expectations in the proposal |
| Copying another decorator's design from an inspiration photo | Concept items stay internal; extract only palette and element cues |

### Open questions

- [ ] Which 2–3 decorators and venues join the pilot?
- [ ] Mobile app first, or a web app for decorators with a mobile client link?
- [ ] Should the paid Gemini "HD render" be offered as a premium feature?
- [ ] Business model: per event, monthly subscription per decorator, or venue license?
- [ ] What share of pilot clients use iPhones, and is it enough to justify a native ARKit viewer earlier?
- [ ] Will venue owners allow permanent small markers (for example a QR plaque by the entrance)?

### Sources

- [Best ComfyUI Models 2026](https://iimagined.ai/blog/best-comfyui-models-2026), image model licenses checked 1 October 2026
- [Qwen-Image-Edit-2511](https://huggingface.co/Qwen/Qwen-Image-Edit-2511)
- [FLUX.2 [klein] 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)
- [AI 3D Model Generation in 2026](https://app.cinevva.com/guides/ai-3d-model-generation-timeline-2026), TRELLIS.2, Hunyuan3D and SAM 3D licenses
- [TRELLIS.2](https://github.com/microsoft/TRELLIS.2)
- [WebXR on iOS: What Actually Works in 2026](https://xrdoctors.pro/blog/webxr-on-ios-what-actually-works)
- [MapAnything](https://github.com/facebookresearch/map-anything)
- [Best Computer Vision Models in 2026](https://roboflow.com/blog/best-computer-vision-models), SAM 3 and RF-DETR-Seg
- [Gemini Developer API pricing](https://ai.google.dev/gemini-api/docs/pricing) and [rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
