// Self-check for the lint rules. Lints good and bad samples as strings and fails if a rule stops working.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { ESLint } from 'eslint'

const eslint = new ESLint({ cwd: fileURLToPath(new URL('..', import.meta.url)) })

const goodComponentCode = `type HeroStageProps = { isSettled: boolean }

export function HeroStage({ isSettled }: HeroStageProps) {
  return <div hidden={!isSettled} />
}
`
const goodSceneCode = `import { Canvas } from '@react-three/fiber'

export function SceneA() {
  return <Canvas />
}
`
const dynamicSceneCode = `export function loadSceneAsync() {
  return import('../scenes/SceneA')
}
`
const heroStageCode = `export function HeroStage() {
  return <div />
}
`
const pageWith3dCode = `import { Canvas } from '@react-three/fiber'

export function HeroStage() {
  return <Canvas />
}
`
const staticSceneCode = `import { SceneA } from './scenes/SceneA'

export function App() {
  return <SceneA />
}
`
const sceneWithPageCode = `import { HeroStage } from '../components/HeroStage'

export function SceneA() {
  return <HeroStage />
}
`
const mainEntryCode = `import { createRoot } from 'react-dom/client'

createRoot(document.body).render(<main />)
`
const pascalParameterCode = `import type { ComponentType } from 'react'

export function IconCard({ icon: Icon }: { icon: ComponentType }) {
  return <Icon />
}
`
const libraryKeyCode = `export const chartOptions = { data: 1 }
export type ChartOptions = { data: number }
export const eventHandlers = { onUpdate: async () => 1, loadSceneAsync: async () => 1 }
export function loadAllAsync(items: number[]) {
  const values = items.map(async (item) => item)
  return Promise.all(values)
}
`
const callbackCode = `import { useCallback } from 'react'

export function useStill() {
  const captureStill = useCallback(async () => 1, [])
  return captureStill
}
`
const reactCallbackCode = `import React from 'react'

export function useStill() {
  const captureStill = React.useCallback(async () => 1, [])
  return captureStill
}
`
const viteHookCode = `export default { plugins: [{ name: 'copy-stills', async closeBundle() {} }] }
`
const fourParameterCode = `export function addOffsets(first: number, second: number, third: number, fourth: number) {
  return first + second + third + fourth
}
`
const threeParameterCode = `export function addOffsets(first: number, second: number, third: number) {
  return first + second + third
}
`

// Each builder makes a sample of an exact size, so the limit and one over it are both tested.
function buildDepthCode(depth) {
  return `export function findDepth(isDeep: boolean) {
${'if (isDeep) {\n'.repeat(depth)}return 1
${'}\n'.repeat(depth)}return 0
}
`
}
function buildFunctionCode(lineTotal) {
  return `export function countLines() {
  let lineCount = 0
${'  lineCount += 1\n'.repeat(lineTotal - 4)}  return lineCount
}
`
}
function buildFileCode(lineTotal) {
  return Array.from({ length: lineTotal }, (unused, index) => `export const line${index} = ${index}\n`).join('')
}
function buildBranchyCode(complexityScore) {
  return `export function countMatches(score: number) {
  let matchCount = 0
${'  if (score > 0) matchCount += 1\n'.repeat(complexityScore - 1)}  return matchCount
}
`
}

// [sample name, file path, code, expected rule IDs]
const samples = [
  ['good component', 'src/components/HeroStage.tsx', goodComponentCode, []],
  ['good scene with 3D', 'src/scenes/SceneA.tsx', goodSceneCode, []],
  ['good script', 'scripts/capture-stills.mjs', 'export const POINT_COUNT = 3\n', []],
  ['import() of a scene', 'src/components/loadScene.ts', dynamicSceneCode, []],
  ['component file name', 'src/components/hero_stage.tsx', heroStageCode, ['local/file-name']],
  ['script file name', 'scripts/captureStills.mjs', 'export const POINT_COUNT = 3\n', ['local/file-name']],
  ['short name', 'src/sample.ts', 'export const pt = 1\n', ['id-length']],
  ['async function name', 'src/sample.ts', 'export async function loadScene() {}\n', ['no-restricted-syntax']],
  ['async arrow name', 'scripts/sample.mjs', 'export const captureStill = async () => 1\n', ['no-restricted-syntax']],
  ['class', 'src/sample.ts', 'export class SceneStore {}\n', ['no-restricted-syntax']],
  ['3D import in page code', 'src/components/HeroStage.tsx', pageWith3dCode, ['no-restricted-imports']],
  ['static scene import', 'src/App.tsx', staticSceneCode, ['no-restricted-imports']],
  ['page import in a scene', 'src/scenes/SceneA.tsx', sceneWithPageCode, ['no-restricted-imports']],
  ['type name', 'src/sample.ts', 'export type stage_props = { title: string }\n', ['@typescript-eslint/naming-convention']],
  ['3 parameters', 'src/sample.ts', threeParameterCode, []],
  ['4 parameters', 'src/sample.ts', fourParameterCode, ['max-params']],
  ['300-line file', 'src/sample.ts', buildFileCode(300), []],
  ['301-line file', 'src/sample.ts', buildFileCode(301), ['max-lines']],
  ['60-line function', 'src/sample.ts', buildFunctionCode(60), []],
  ['61-line function', 'src/sample.ts', buildFunctionCode(61), ['max-lines-per-function']],
  ['complexity 10', 'src/sample.ts', buildBranchyCode(10), []],
  ['complexity 11', 'src/sample.ts', buildBranchyCode(11), ['complexity']],
  ['block depth 3', 'src/sample.ts', buildDepthCode(3), []],
  ['block depth 4', 'src/sample.ts', buildDepthCode(4), ['max-depth']],
  // The 3D library and the scenes
  ['three outside components', 'src/sample.ts', "export { Vector3 } from 'three'\n", ['no-restricted-imports']],
  ['fiber outside components', 'src/hooks/useStill.ts', "export { useFrame } from '@react-three/fiber'\n", ['no-restricted-imports']],
  ['import() of three', 'src/sample.ts', "export const loadThreeAsync = () => import('three')\n", ['no-restricted-syntax']],
  ['import() of drei', 'src/App.tsx', "export const loadDreiAsync = () => import('@react-three/drei')\n", ['no-restricted-syntax']],
  ['import() template', 'src/sample.ts', 'export const loadThreeAsync = () => import(`three`)\n', ['no-restricted-syntax']],
  ['import() of three in a scene', 'src/scenes/loadThree.ts', "export const loadThreeAsync = () => import('three')\n", []],
  ['static scene import in main', 'src/main.tsx', staticSceneCode, ['no-restricted-imports']],
  ['scenes index beside', 'src/App.tsx', "export { SceneA } from './scenes'\n", ['no-restricted-imports']],
  ['scenes index above', 'src/components/loadScene.ts', "export { SceneA } from '../scenes'\n", ['no-restricted-imports']],
  ['main entry file', 'src/main.tsx', mainEntryCode, []],
  ['camelCase component file', 'src/components/heroStage.tsx', heroStageCode, ['local/file-name']],
  // Async names and classes
  ['library keys and map', 'src/sample.ts', libraryKeyCode, []],
  ['async object method', 'src/sample.ts', 'export const sceneLoader = { async load() {} }\n', ['no-restricted-syntax']],
  ['async property', 'scripts/sample.mjs', 'export const sceneLoader = { load: async () => 1 }\n', ['no-restricted-syntax']],
  ['async useCallback', 'src/useStill.ts', callbackCode, ['no-restricted-syntax']],
  ['class expression', 'src/sample.ts', 'export const SceneStore = class {}\n', ['no-restricted-syntax']],
  ['class in a script', 'scripts/sample.mjs', 'export class SceneStore {}\n', ['no-restricted-syntax']],
  ['class in a scene', 'src/scenes/sceneStore.ts', 'export class SceneStore {}\n', ['no-restricted-syntax']],
  ['.js file name', 'scripts/capture_stills.js', 'export const POINT_COUNT = 3\n', ['local/file-name']],
  ['snake_case variable', 'src/sample.ts', 'export const point_count = 3\n', ['@typescript-eslint/naming-convention']],
  ['async React.useCallback', 'src/useStill.ts', reactCallbackCode, ['no-restricted-syntax']],
  // A scene and page code
  ['components index in a scene', 'src/scenes/sceneStage.ts', "export { HeroStage } from '../components'\n", ['no-restricted-imports']],
  ['App in a scene', 'src/scenes/sceneStage.ts', "export { App } from '../App'\n", ['no-restricted-imports']],
  ['App.tsx from a nested scene', 'src/scenes/hero/sceneStage.ts', "export { App } from '../../App.tsx'\n", ['no-restricted-imports']],
  ['page import in a .js scene', 'src/scenes/scene-stage.js', "export { HeroStage } from '../components'\n", ['no-restricted-imports']],
  ...['../components', '../components/HeroStage', '../App'].map((pagePath) => [
    `import() of ${pagePath} in a scene`, 'src/scenes/sceneStage.ts', `export const loadPageAsync = () => import('${pagePath}')\n`, ['no-restricted-syntax'],
  ]),
  ['import() template of page code', 'src/scenes/sceneStage.ts', 'export const loadPageAsync = () => import(`../components`)\n', ['no-restricted-syntax']],
  ['import() of a scene file in a scene', 'src/scenes/sceneStage.ts', "export const loadTimelineAsync = () => import('./sceneTimeline')\n", []],
  ['package path that ends in app', 'src/scenes/sceneStage.ts', "export { initializeApp } from 'firebase/app'\n", []],
  // Vite names the keys of a plugin, only in its config file
  ['Vite async hook', 'vite.config.ts', viteHookCode, []],
  ['other async key in the Vite config', 'vite.config.ts', 'export default { async copyStills() {} }\n', ['no-restricted-syntax']],
  ['Vite hook name in another file', 'src/sample.ts', viteHookCode, ['no-restricted-syntax']],
  // Denied names and PascalCase parameters
  ...['res', 'data', 'tmp', 'temp', 'val', 'obj', 'arr', 'foo', 'bar'].map((deniedName) => [
    `denied name ${deniedName}`, 'scripts/sample.mjs', `export const ${deniedName} = 1\n`, ['local/denied-name'],
  ]),
  ['denied function name', 'src/sample.ts', 'export function tmp() {}\n', ['local/denied-name']],
  ['denied parameter', 'src/sample.ts', 'export const readSize = (data: string) => data.length\n', ['local/denied-name']],
  ['PascalCase parameter', 'src/components/IconCard.tsx', pascalParameterCode, []],
]

async function assertSampleRulesAsync([sampleName, filePath, code, expectedRuleIds]) {
  const [lintResult] = await eslint.lintText(code, { filePath })
  // Severity 2 is an error. A rule that drops to a warning must fail this check.
  const errorMessages = lintResult.messages.filter((message) => message.severity === 2)
  const foundRuleIds = [...new Set(errorMessages.map((message) => message.ruleId))].sort()
  assert.deepEqual(foundRuleIds, expectedRuleIds, `${sampleName} (${filePath}): ${JSON.stringify(lintResult.messages)}`)
}

await Promise.all(samples.map(assertSampleRulesAsync))
assert.equal(await eslint.isPathIgnored('.github/modernize/sample.js'), true, 'ESLint must skip .github/modernize/')
console.log(`code-rules-test: ${samples.length} samples passed`)
