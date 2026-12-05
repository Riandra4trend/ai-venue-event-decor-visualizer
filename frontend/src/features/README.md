# Building a feature (frontend contract)

Owner of this file and of everything outside `src/features/**`: **FE0 (frontend shell)**. Binding rules come
from `docs/ARCHITECTURE.md` §6; this page shows how to apply them. Each feature agent owns only
`src/features/<feature>/**` and `src/i18n/locales/{en,id}/<feature>.json` (§8). Never edit shell files; if
the shell has a genuine bug, make a minimal fix and report it.

```
src/features/<feature>/
  routes.tsx        # REQUIRED: export const routes: FeatureRoute[]  (auto-discovered, no registration)
  pages/            # one component per route, default-exported, loaded with React.lazy
  components/       # feature-only components
  api.ts            # typed request functions + React Query hooks / query keys
  hooks.ts          # feature hooks
  *.test.ts(x)      # vitest unit tests (libs, helpers, components)
```

## 1. Routes, layouts, navigation

`src/app/featureRegistry.ts` finds every `src/features/*/routes.tsx` (eager `import.meta.glob`), validates
each route and builds the router + sidebar. Invalid routes are skipped and logged (event
`feature_registry.invalid_routes` in the browser console), so check the console after adding routes.

```tsx
// src/features/venues/routes.tsx
import { lazy } from 'react';
import { Building2 } from 'lucide-react';
import type { FeatureRoute } from '@/app/types';

export const routes: FeatureRoute[] = [
  {
    path: '/venues',
    Component: lazy(() => import('./pages/VenueListPage')),   // page = default export
    layout: 'app',
    permission: 'venue.read',                                  // optional; Forbidden page when missing
    nav: { labelKey: 'nav.title', ns: 'venues', icon: Building2, order: 20 },  // sidebar entry
  },
  { path: '/venues/new', Component: lazy(() => import('./pages/VenueNewPage')), layout: 'app', permission: 'venue.write' },
  { path: '/venues/:venueId', Component: lazy(() => import('./pages/VenueDetailPage')), layout: 'app', permission: 'venue.read' },
];
```

| `layout` | Shell | Auth |
|---|---|---|
| `app` | sidebar (desktop) / drawer (phone), top bar with org switcher, language, user menu | required → `/login?next=…` |
| `public` | minimal branded header + footer, mobile-first (login, `/s/:token` share pages) | none |
| `bare` | full screen, no chrome, dark background (AR / 3D / live camera) | required, except paths starting with `/s/` |

Rules enforced by the registry: paths are unique across features (first feature alphabetically wins, the
other is reported); `nav` only on `app` routes without `:params`; `permission`/`nav.permission` must be a
known permission (`src/lib/permissions.ts`); routes served without login (`public`, or `bare` under `/s/`)
cannot have a `permission`; `*` is reserved for the shell's 404. `nav.labelKey` is looked up in namespace
`nav.ns`; `nav.order` sorts the sidebar; use dashboard 10, events 20, clients 30, venues 40, catalog 50,
templates 60, metrics 80, settings 90 (the shell's fallback Home is 0). A nav item is hidden when the role
lacks `nav.permission ?? permission`.
Use only the paths §6 assigns to your package. The shell supplies `/login`, `/register`, a 404 page, a
Forbidden page and a fallback home at `/` (replaced as soon as F8 registers `/`); `/profile` appears in the
user menu once a feature registers it. `/health` (web and API versions, no login) belongs to `features/health`.

Every page is wrapped in `Suspense` (spinner) and its own error boundary (a crash shows a retry panel and
keeps the shell usable; an `ApiError` 404/403 thrown while rendering shows the Not-found/Forbidden page).
Set the browser title with `useDocumentTitle(t('title'))` from `@/lib/hooks`.

## 2. Texts (i18n): Indonesian and English are both mandatory

Add `src/i18n/locales/en/<ns>.json` **and** `src/i18n/locales/id/<ns>.json` (same keys). They are bundled
automatically; no registration. Default language is `id`. `src/i18n/i18n.test.ts` fails when the two files do
not have identical keys or `{{placeholders}}` (plural suffixes `_one`/`_other` are compared by base key;
Indonesian only needs `_other`).

```tsx
const { t } = useTranslation('venues');
t('title');                          // venues namespace
t('common:actions.save');            // shared words: actions.*, states.*, errors.*, validation.*, confirm.*
t('photos', { count: n });           // plurals: "photos_one"/"photos_other" (en), "photos_other" (id)
enumLabel('ZoneLabel', 'pelaminan'); // enum labels (src/lib/enums.ts, locales/*/enums.json), never hard-code
enumOptions('EventType');            // [{ value, label }] for <Select options=…>
```

Missing keys fall back to `common`, then to English. Never concatenate translated fragments; use
interpolation. Format values with `src/lib/format.ts` (below), never `toLocaleString` ad hoc.

Enum values, enum labels and the permission matrix are owned by the backend (`app/core/enums.py`,
`app/core/permissions.py`, also served by `GET /meta/enums`). `src/lib/contract.test.ts` fails when
`src/lib/enums.ts`, `src/lib/permissions.ts` or `locales/*/enums.json` drift from the backend export in
`src/lib/__fixtures__/contract.json`. Do not edit these files (or the fixture) in a feature; ask the foundation.

## 3. Calling the API

```ts
// src/features/venues/api.ts
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { ListResponse } from '@/api/types';
import type { Schema } from '@/api/schema';

export type VenueOut = Schema<'VenueOut'>;            // ≡ components['schemas']['VenueOut']
export type VenueCreate = Schema<'VenueCreate'>;

export const venueKeys = {
  all: ['venues'] as const,
  list: (params: { q?: string; scope?: string; offset?: number }) => ['venues', 'list', params] as const,
  detail: (id: string) => ['venues', 'detail', id] as const,
};

export function useVenues(params: { q?: string; scope?: string; offset?: number }) {
  return useQuery({
    queryKey: venueKeys.list(params),
    queryFn: ({ signal }) => api.get<ListResponse<VenueOut>>('/venues', { query: { ...params, limit: 24 }, signal }),
    placeholderData: (previous) => previous,          // keep the old page while paginating
  });
}

export function useCreateVenue() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: VenueCreate) => api.post<VenueOut>('/venues', body),
    onSuccess: () => qc.invalidateQueries({ queryKey: venueKeys.all }),
  });
}
```

* `api.get/post/put/patch/delete<T>(path, …)`: paths are relative to `/api/v1` (`/files/…` and absolute
  URLs pass through). The client adds `Authorization`, `X-Org-Id` (current org) and `Accept-Language`, refreshes
  the session once on 401 (single-flight across requests and tabs) and logs out when that fails.
  `query` arrays repeat the key (`?ids=a&ids=b`), `null`/`undefined` are dropped. 204 → `undefined`.
* Errors are always `ApiError { status, code, message, details, requestId, retryAfter }` (`@/api/errors`);
  `message` is already localized. `err.fieldErrors()` maps 422 details to `{ field: message }` for forms;
  check `err.code` for domain cases (`scene.revision_conflict` → reload + retry, `org.not_member` is handled by
  the shell). Cancelled requests reject with an `AbortError` (`isAbortError(err)`), never an `ApiError`.
* Failed **mutations** are toasted automatically unless you pass `onError` or `meta: { suppressErrorToast: true }`.
  Failed **queries** are not toasted; render them (section 6).
* Types: `docs/openapi.json` → `npm run gen:api` → `src/api/openapi.gen.d.ts`, re-exported by `@/api/schema`
  (`components`, `paths`, `operations`, `Schema<'Name'>`). Names that the document does not define yet are
  `any`, so you can code against an endpoint whose backend is still in progress; after the backend re-exports
  the document, run `npm run gen:api` (anyone may) and `npm run check:api` (lists unknown names). JSON column
  shapes from §4 (Scene.data, DesignBrief…) are typed by their schemas once exported. Hand-written shared
  shapes: `@/api/types` (`ListResponse<T>`, `JobOut<T>`, `PageParams`).
* Lists: `{ items, total, limit, offset }` → `<Pagination total limit offset onChange={setOffset} />`.
* Uploads: `api.upload<T>(path, formData, { onProgress, signal, method })` (XHR, real progress), or the hook
  `useUpload<T>()` → `{ upload, progress, status, error, abort }`. Build forms with `buildFormData({ file, shot_type })`
  and validate with `validateFiles(files, { accept: IMAGE_ACCEPT, maxSizeMB: MAX_UPLOAD_MB })` (`@/lib/upload`).
* Downloads that need auth (PDF, PNG): `downloadFile(path, filename)`; signed `/files/...` URLs from the API can
  be used directly in `<img src>` / `<a href download>`.
* WebSocket URL for live sync: `buildWsUrl('/ws/scenes/' + id, { access_token: getAccessToken(), org_id: getOrgId() })`
  (`buildWsUrl` from `@/api/client`; `getAccessToken`, `getOrgId` from `@/lib/auth`).
* Share pages (`/s/:token`, no login): `const share = publicApi(token)`; paths are relative to
  `/api/v1/public/share/{token}`; it never sends the vendor session. After `POST /voters` call
  `setVoterToken(token, voter_token, voter)`, after `POST /unlock` call `setShareSession(token, share_session)`;
  both are persisted per share token and sent as `X-Voter-Token` / `X-Share-Session` on every request (cleared
  automatically when the server rejects them). Read them reactively with `useShareState(token)`.

## 4. Background jobs

Endpoints that enqueue work return a job (`JobOut`). Poll it with `useJob` (`@/lib/jobs`): 0.5 s → ×1.5 → 3 s
backoff, stops at `succeeded | failed | cancelled` or when the job is gone (404).

```tsx
const generate = useMutation({ mutationFn: (body: PreviewRequest) => api.post<{ generation: GenerationOut; job: JobOut }>('/previews', body) });
const job = useJob<PreviewResult>(generate.data?.job.id, {
  initialJob: generate.data?.job,
  onSuccess: () => qc.invalidateQueries({ queryKey: previewKeys.forPhoto(photoId) }),
});
// job.status, job.progress (0..1), job.progressMessage, job.result, job.error, job.isRunning, job.cancel()
<ProgressBar value={job.isRunning ? job.progress : null} label={job.progressMessage ?? t('common:states.processing')} />
```

Outside React use `waitForJob(id, { signal, onUpdate })`.

## 5. Session and permissions

```ts
import { useAuth, useCan, useCanFn } from '@/lib/auth';
const { user, org, role, memberships, switchOrg, logout } = useAuth();
const canEdit = useCan('venue.write');                                    // one permission
const can = useCanFn();  items.filter((i) => can(i.permission));           // inside loops
```

Route-level `permission` is enforced by the shell. Inside pages, hide or disable actions the role cannot use
(the backend is the authority and answers 403 anyway). Never show prices to roles without `catalog.price` /
`quote.read`. Cross-org resources answer **404**, so render your not-found state.

## 6. Page states and shared components

Every page handles loading, empty, error (with retry), forbidden and not-found. `QueryState` does all five:

```tsx
export default function VenueListPage() {
  const { t } = useTranslation('venues');
  useDocumentTitle(t('title'));
  const canWrite = useCan('venue.write');
  const [offset, setOffset] = useState(0);
  const venues = useVenues({ offset });
  return (
    <>
      <PageHeader title={t('title')} actions={canWrite && <ButtonLink to="/venues/new">{t('add')}</ButtonLink>} />
      <QueryState query={venues} loading={<SkeletonCards />} empty={<EmptyState title={t('empty.title')} />}>
        {(page) => (
          <>
            <VenueGrid venues={page.items} />
            <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} className="mt-6" />
          </>
        )}
      </QueryState>
    </>
  );
}
```

UI kit, `import { … } from '@/components/ui'`: Button, ButtonLink, IconButton, Input, Textarea, Select, Checkbox,
Switch, Slider, SegmentedControl, Field / FieldGroup (label + hint + error with ARIA wiring for the control
inside), Card / CardHeader / CardBody / CardFooter, Badge, Alert, Avatar, Modal, Drawer, Popover, Menu, Tabs /
TabList / Tab / TabPanel, Toast (`toast.success(…)`, `toast.error(err)`, `useToast()`), Spinner / LoadingBlock,
Skeleton / SkeletonText / SkeletonCards, EmptyState, ErrorState (`onRetry`), QueryState, PageHeader (title,
breadcrumbs, back link, actions), ConfirmDialog / `useConfirm()` (async `onConfirm`, stays open on error,
`requireText` for irreversible actions), Pagination, DataTable (sortable, clickable rows, `hideBelow` for
phones), ColorInput (hex + swatches), FileDrop (drag & drop + camera button on phones, validation messages),
ProgressBar (determinate / indeterminate), Stepper (wizards), LanguageSwitcher, VisuallyHidden.

Media, `import { … } from '@/components/media'`:
* `AIImage`: **every** generated image must be shown through it (or `AIBadge`): badge "AI preview",
  `variant="inspiration"` for inspiration mode, `variant="ar"` for AR captures, `variant="none"` only for
  original venue photos (DV-FR-70/31).
* `BeforeAfter`: accessible comparison slider (original photo vs preview).
* `ImagePins`: numbered pins at normalized `x,y` (0..1) with keyboard placement; `onAdd` for new comments.
* `ZoomableImage`: wheel / pinch / keyboard zoom; children (pins, masks) zoom with the image.
* `MaskCanvas`: brush / lasso / erase mask at photo resolution, undo/redo, `toBlob()` → binary PNG for the API.

## 7. Libraries

| Import | What |
|---|---|
| `@/lib/format` | `formatIDR(12500000)` → `Rp 12.500.000` (money is integer IDR), `parseIDR`, `formatDate` (date-only strings never shift), `formatDateTime` / `formatTime` (org timezone), `formatRelative`, `formatMeters`, `formatArea`, `formatDimensions`, `formatNumber`, `formatPercent`, `formatBytes`, `formatDuration`, `parseLocaleNumber` |
| `@/lib/enums` | every backend enum as a tuple + type (`ZONE_LABELS`, `ZoneLabel`, …), `enumLabel`, `enumOptions`, `isEnumValue`, `isTerminalJobStatus`, `PROTECTED_ZONE_LABELS` |
| `@/lib/permissions` | `PERMISSIONS`, `can(role, perm)`, `canAll`, `canAny` (mirror of the backend matrix) |
| `@/lib/color` | hex parsing/normalizing, sRGB ⇄ linear, OKLab / OKLCh, `mixHex`, `deltaEOK`, WCAG `contrastRatio`, `readableTextColor` |
| `@/lib/recolor` | instant recolor (§2.12): `RecolorRenderer` (WebGL2, CPU fallback, video frames, context-loss safe), `useRecolorRenderer()`, CPU `recolorImageData`, identical formula to `backend/app/imaging/recolor.py` |
| `@/lib/image` | `loadImage`, `downscaleToCanvas`, `canvasToBlob`, `maskCanvasToPngBlob`, `blobToBase64` (`mask_png_b64`), `base64ToBlob`, `isHeic` |
| `@/lib/upload` | `validateFiles`, `matchesAccept`, `buildFormData`, `useUpload`, `IMAGE_ACCEPT`, `GLB_ACCEPT`, `USDZ_ACCEPT`, `PDF_ACCEPT`, `MAX_UPLOAD_MB` |
| `@/lib/device` | `isIOS`, `isAndroid`, `isMobile`, `supportsWebXR('immersive-ar' \| 'immersive-vr')`, `supportsCameraAccess`, `supportsARQuickLook`, `hasWebGL2`, `prefersReducedMotion` |
| `@/lib/hooks` | `useDocumentTitle`, `useOnlineStatus`, `useMediaQuery`, `useDebouncedValue` |
| `@/lib/storage` | safe `localStorage` helpers; prefix feature keys with `dv.<feature>.` |
| `@/lib/logger` | `logger.debug/info/warn/error(LOG_EVENT.NAME, { err, requestId, ... }, { throttleMs })`: structured logs (JSON lines in production, readable in development, level from `VITE_LOG_LEVEL`) with secrets, emails, phone numbers and URL credentials redacted |

## 8. Conventions

* Mobile-first for `/s/*`, capture wizards, setup checklist and AR pages; everything must work at 360 px wide.
  Controls are ≥ 40 px tall on touch; inputs use 16 px text on phones (no iOS zoom); the kit does this.
* Accessibility: keyboard reachable, visible focus (global ring), labels on every control (`Field`), `aria-*`
  on custom widgets, contrast ≥ 4.5:1 (use the design tokens: `text-fg`, `text-fg-muted`, `bg-surface`,
  `accent-*`, `gold-700+` for gold text).
* Styling: Tailwind v4 utilities + tokens from `src/index.css`; `cn()` from `@/lib/cn` to merge classes.
* Logging: use `logger` from `@/lib/logger` with an event name added to `LOG_EVENT`, never `console.*`. Do not log tokens, passwords or URLs with query strings; throttle anything that can repeat in a loop
* No new npm dependencies (§0.4). No `TODO`/placeholder for P0 behavior. No hard-coded user-facing text.
* Do not import another feature's internals; shared needs go through the shell (ask FE0) or duplicate small
  helpers locally.

## 9. Tests

`npm test` (vitest, jsdom). `src/test/utils.tsx` provides:

```tsx
import { mockFetch, renderWithProviders } from '@/test/utils';

it('lists venues', async () => {
  const http = mockFetch([{ method: 'GET', path: '/api/v1/venues', body: { items: [venue], total: 1, limit: 24, offset: 0 } }]);
  renderWithProviders(<VenueListPage />, { route: '/venues', auth: { role: 'designer' } });
  expect(await screen.findByText('Ballroom Melati')).toBeInTheDocument();
  expect(http.calls[0]!.url.searchParams.get('limit')).toBe('24');
});
```

`renderWithProviders(ui, { route, path, routes, auth: { role } | mockAuth(…), queryClient })` mounts the app
providers around a memory router (`path` enables `useParams`); `mockFetch(routes)` stubs `fetch` and records
calls; `jsonResponse(body, { status })` builds responses. The UI language in tests is `id` (assert Indonesian
texts or switch with `i18n.changeLanguage('en')`). Fill inputs with `user.click(el); user.paste(text)`, because
typing long strings key by key is slow in jsdom.

Before finishing, from `frontend/` (never `npx`): `npm run typecheck`, `npm test`, `npm run build`.
Also available: `npm run check:api` (API type names unknown to `docs/openapi.json`), `npm run gen:api`
(refresh API types), `npm run check:webgl` (runs the WebGL2 recolor against the CPU reference in headless
Chrome/Edge; use it after touching anything that renders recolors).
