---
name: ts-conventions
description: Apply this repository's TypeScript conventions. Load this BEFORE writing or editing any .ts/.tsx file under frontend/ (the React app in src/, the Cloudflare Worker in worker/, the scripts), including a one-line change, and re-check it before calling the work done. Covers the React component signature (`const X: FC<TProps> = (props): ReactElement =>`, props read as `props.x`), arrow functions only, no plain strings (user-facing copy in the i18n locale files, domain keys in shared const objects), the 200-line file limit, logic/UI separation, T/I/E naming prefixes, conditionals and collections without new switch chains, the logger instead of console, explicit return types everywhere, and no em dashes anywhere in the repository.
---

# TypeScript conventions

Rules for every `.ts`/`.tsx` file written or edited under `frontend/`. A new file follows all of them. An existing file gets targeted edits that follow them where the edit lands; converting the rest of a file is a change of its own, never a side effect of a fix.

Read the whole file before writing code, and run through it again before calling the work done; the rule most often missed on the second pass is **no plain strings**.

## React component signature

Every component is written exactly like this:

```tsx
const HealthPage: FC = (): ReactElement => { ... };

export const ErrorReference: FC<TErrorReferenceProps> = (props): ReactElement => { ... };
```

Three parts, all required:

1. The const carries `FC`, or `FC<TProps>` when the component takes props
2. The return type `ReactElement` is still written out, even though `FC` implies it
3. **Props are never destructured in the parameter list.** The parameter is a single `props`, and values are read as `props.reference`

The one case that destructures is a props type with defaults or a rest element, where the destructuring moves to the first line of the body and the rest element is named `rest`, never `props`:

```tsx
const Card: FC<ComponentProps<"div">> = (props): ReactElement => {
	const { className, ...rest } = props;
	return <div className={cn("rounded-lg", className)} {...rest} />;
};
```

## Arrow functions only

Every function is an arrow function assigned to a `const`: components, hooks, helpers, the Worker's handlers and scripts. The `function` keyword is used only for a generator, which an arrow function cannot express.

## No plain strings

Every string that carries meaning is named by a shared constant and referenced from there. A literal typed directly into a file is a bug waiting for the day someone changes it in three places out of four.

**User-facing copy** (labels, status text, error messages, empty states, button text) lives in `frontend/src/i18n/locales/{en,id}/<namespace>.json`, always in both languages, and is read with `t()` from `react-i18next`. A component holds the namespace and the keys as constants, never the sentence:

```tsx
const NAMESPACE = "common";
const MESSAGE_KEY = { REQUEST_ID: "errors.requestId" } as const;
```

The Worker has no i18next, so its few messages live in `frontend/worker/messages.ts`, in both languages.

**Domain keys and enum-like values** (statuses, error codes, query keys, storage keys, header names, log events) live in a shared const object near their domain, with the union type derived from it:

```ts
export const HEALTH_VIEW_STATUS = { OK: "ok", DEGRADED: "degraded", DOWN: "down" } as const;
export type THealthViewStatus = (typeof HEALTH_VIEW_STATUS)[keyof typeof HEALTH_VIEW_STATUS];
```

Reference the constant at every call site, including comparisons and object literals, where a stale literal still compiles and silently never matches. Values that mirror the backend (`src/lib/enums.ts`, `src/lib/permissions.ts`, `src/lib/__fixtures__/contract.json`) follow the backend's contract export (`make contract`), and both test suites fail when they drift.

**Exempt:** Tailwind class strings inside `className`, and route paths handled by the router's own API.

## File size

200 lines at most. Split by responsibility (one component, one hook, one helper module per file), not by mechanically chopping a large file in half.

## Separate logic from UI

Components render. Nothing else. Data fetching, mutations, derived state and business logic live in a hook or a helper module, never inline in JSX:

```
features/health/components/HealthPanel.tsx   renders, no useQuery
features/health/hooks/useHealth.ts           owns the query and the derived status
```

## No comments

Code has to read clearly enough that a comment adds nothing. Rename the variable, extract the function, or restructure the condition instead of explaining it. A genuine external constraint or workaround belongs in the pull request description or a README, not in the source file.

## No em dashes

The rule and the rewrites that replace it are in `AGENTS.md`, and they cover source files, tests and copy too. A placeholder for an empty value is a plain hyphen, through a shared `NOT_SET = "-"` constant.

## Naming prefixes

- `T` for anything declared with `type`: `THealthState`, `TApiHealth`, `TErrorReferenceProps`. An object-shaped `type` alias is still a `type`, so it gets `T`, never `I`
- `I` only for a literal `interface` declaration, which is rare here; the legitimate case is declaration merging into a third-party module
- `E` for enums and for error classes

Every new type alias, interface, enum and error class carries its prefix.

## No inline object types on inputs

A parameter is never typed with an object literal (`input: { title: string }`). API shapes come from the types generated from `docs/openapi.json` (`import type { components } from "@/api/schema"`); everything else gets a named `T` type. Never hand-write a twin of a generated type.

## Conditionals and collections

The shared standard uses `ts-pattern` for conditionals with more than one meaningful case and `@mobily/ts-belt` for arrays and objects. Neither is installed in this repository. Until one is added, in its own change:

- Write no new `switch` statement and no nested ternary. Use a lookup object typed with `Record<TKey, ...>`, or early returns
- A single ternary for one true/false branch is fine (`pending ? <Spinner /> : <Content />`)
- Use native array and object methods without mutating their input

## Logging

Never call `console` directly. In the app, log through `logger` from `@/lib/logger` with an event from `LOG_EVENT`; in the Worker, through `workerLogger(env)` from `worker/log.ts`. Both redact before writing (`src/lib/redact.ts`). Log an error by event name and fields, and never paste a server response or a token into a message. A call that can repeat passes `throttleMs`.

## Errors

Every failed request becomes an `ApiError` (`src/api/errors.ts`). Show its localized message, show the request id with `ErrorReference` for a server error so a report can be matched to the backend log, and never show raw exception text to the user.

## Explicit return types

Every function, arrow function and method declares its return type. Never rely on inference: not for one-liners, not for callbacks passed to a library, not for anything exported.

```ts
const toViewStatus = (pending: boolean, data: TApiHealth | undefined): THealthViewStatus => { ... };
```

## Formatting

New files use the settings in `frontend/biome.json`: tab indentation, double quotes and semicolons. Older files keep their own formatting until they are rewritten as a whole, so a fix never arrives buried in a reformatted file.
