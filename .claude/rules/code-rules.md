# Code rules

Applies to all new and changed code: site, scripts and hooks. Do not rename or restructure old code unasked. If you fix an old hit, run `npx eslint . --prune-suppressions` and commit `eslint-suppressions.json`.

## Naming

| Thing | Rule | Good | Bad | Checked by |
|---|---|---|---|---|
| Function | Verb, entity, qualifier | `loadSceneAsync` | `load`, `doIt` | Reviewer |
| Async function | Ends in `Async` | `captureStillAsync` | `capture` | Lint |
| Variable | Says what it holds | `settledPointCount` | `res`, `data`, `tmp` | Lint and reviewer |
| Short names | 3 letters or more. Exceptions: `i`, `x`, `y`, `z`, `id`, `gl`, `fs`, `os`, `js` | `point` | `p` | Lint |
| Collection | Plural | `blockOffsets` | `blockOffsetList` | Reviewer |
| Boolean | Starts with `is`, `has`, `can` or `should` | `isSettled` | `settled` | Reviewer |
| Component and its file | PascalCase | `HeroScene.tsx` | `hero_scene.tsx` | Lint |
| Hook | Starts with `use` | `useReducedMotion` | `getReducedMotion` | Reviewer |
| Event prop, event function | `on...`, `handle...` | `onSettle`, `handleSettle` | `settleCb` | Reviewer |
| Type | PascalCase | `HeroSceneProps` | `props_t` | Lint |
| Fixed constant | UPPER_CASE is allowed | `POINT_COUNT` | | Lint |
| Script file | Lowercase with hyphens | `capture-stills.mjs` | `captureStills.mjs` | Lint |
| Python | snake_case. Classes in CapWords (PEP 8) | `check_touches` | `checkTouches` | Reviewer |

An async React event function is the only exception to `Async`. Give it a plain function that calls the async one.

## SOLID for this project

This code has functions and components, not classes. Each letter has one meaning here.

| Letter | Rule here | Example | Checked by |
|---|---|---|---|
| S, single responsibility | One unit has one reason to change. Split page layout, 3D drawing and test code | `HeroScene` picks still or canvas. `SceneA` draws | Lint for size. Reviewer for purpose |
| O, open-closed | Extend with `children` or a new component. Do not add a flag that changes the behavior inside | `<Section>{cards}</Section>` | Reviewer |
| L, Liskov substitution | Units with the same props type are interchangeable. No class inheritance | A still and a canvas both fill the same stage | Lint: no class. Reviewer |
| I, interface segregation | Take only the inputs that you use. 3 parameters at most | `isSmallScreen`, not the whole `window` | Lint for count. Reviewer |
| D, dependency inversion | Page code does not know the 3D library. Dependencies go one way: page to scene, by `import()` | Only `src/scenes/` imports `three` | Lint |

## Limit on SOLID

- Do not add an interface, a layer or an option for a need that does not exist yet.
- Some duplication is fine. Extract shared code at the third use, or when the parts must change together.
- If SOLID and the simplest working code disagree, the simplest code wins. The reviewer decides.
