// Lint rules for naming and SOLID (.claude/rules/code-rules.md). eslint.config.js spreads them in.
import path from 'node:path'
import tseslint from 'typescript-eslint'

const COMPONENT_FILE = /^[A-Z][A-Za-z0-9]*$/ // HeroScene.tsx
const MODULE_FILE = /^[a-z][A-Za-z0-9]*$/ // sceneTimeline.ts, main.tsx
const SCRIPT_FILE = /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/ // capture-stills.mjs

// ESLint core has no file name rule, so this one is local. No package is necessary.
const fileNameRule = {
  create: (context) => ({
    Program(node) {
      const { name, ext } = path.parse(context.filename)
      const baseName = name.replace(/\.(d|config)$/, '')
      const allowedPatterns = ext === '.tsx' ? [COMPONENT_FILE, MODULE_FILE] : ext === '.ts' ? [MODULE_FILE, SCRIPT_FILE] : [SCRIPT_FILE]
      if (!allowedPatterns.some((pattern) => pattern.test(baseName))) {
        context.report({ node, message: `File name "${name}${ext}" does not follow the naming rule.` })
      }
    },
  }),
}

const asyncNameSelectors = [
  { selector: 'FunctionDeclaration[async=true]:not([id.name=/Async$/])', message: 'An async function name ends in Async.' },
  { selector: 'VariableDeclarator[init.async=true]:not([id.name=/Async$/])', message: 'An async function name ends in Async.' },
]

const sharedRules = {
  // Naming
  'local/file-name': 'error',
  'id-length': ['error', { min: 3, properties: 'never', exceptions: ['i', 'x', 'y', 'z', 'id', 'gl', 'fs', 'os', 'js'] }],
  'id-denylist': ['error', 'res', 'data', 'tmp', 'temp', 'val', 'obj', 'arr', 'foo', 'bar'],
  'no-restricted-syntax': ['error', ...asyncNameSelectors],
  // Single responsibility: the part that a tool can measure
  'max-lines': ['error', { max: 300, skipBlankLines: true, skipComments: true }],
  'max-lines-per-function': ['error', { max: 60, skipBlankLines: true, skipComments: true }],
  complexity: ['error', 10],
  'max-depth': ['error', 3],
  // Interface segregation: few inputs
  'max-params': ['error', 3],
}

export default [
  {
    files: ['**/*.{ts,tsx,js,mjs}'],
    plugins: { local: { rules: { 'file-name': fileNameRule } } },
    rules: sharedRules,
  },
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: { parser: tseslint.parser },
    plugins: { '@typescript-eslint': tseslint.plugin },
    rules: {
      '@typescript-eslint/naming-convention': [
        'error',
        { selector: 'default', format: ['camelCase'], leadingUnderscore: 'allow' },
        { selector: 'import', format: ['camelCase', 'PascalCase'] },
        { selector: 'variable', format: ['camelCase', 'PascalCase', 'UPPER_CASE'] },
        { selector: 'function', format: ['camelCase', 'PascalCase'] },
        { selector: 'typeLike', format: ['PascalCase'] },
        { selector: ['objectLiteralProperty', 'typeProperty'], format: null },
      ],
    },
  },
  {
    files: ['**/src/**/*.{ts,tsx}'],
    rules: {
      // Liskov substitution: no class, so no inheritance to break
      'no-restricted-syntax': ['error', ...asyncNameSelectors, { selector: 'ClassDeclaration', message: 'Use function components and hooks. Do not write a class.' }],
    },
  },
  {
    // Dependency inversion: page code does not know the 3D library. import() of a scene stays allowed.
    files: ['**/src/App.tsx', '**/src/components/**/*.{ts,tsx}'],
    rules: {
      'no-restricted-imports': ['error', { patterns: [
        { group: ['three', 'three/*', '@react-three/*'], message: 'Only src/scenes/ uses the 3D library.' },
        { group: ['**/scenes/*'], message: 'Load a scene with import(), so text renders first.' },
      ] }],
    },
  },
  {
    files: ['**/src/scenes/**/*.{ts,tsx}'],
    rules: { 'no-restricted-imports': ['error', { patterns: [{ group: ['**/components/**'], message: 'A scene does not import page code.' }] }] },
  },
]
