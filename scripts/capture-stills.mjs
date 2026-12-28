// Makes the 3 stills from the built page. Run `npm run build` first, then `node scripts/capture-stills.mjs`.
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { preview } from 'vite'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const STILLS_DIR = path.join(ROOT, 'public', 'stills')
const PORT = 4174
const MAX_BYTES = 60000
const WAIT_MS = 30000
const WEBP_QUALITIES = [0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3]
// Each viewport times its scale gives a stage of 1600 x 900. Under 640 px the scene has 120 points.
const STILLS = [
  { file: 'hero-start.webp', width: 1600, height: 1200, scale: 1, isSettled: false },
  { file: 'hero-start-small.webp', width: 400, height: 800, scale: 4, isSettled: false },
  { file: 'hero-still.webp', width: 1600, height: 1200, scale: 1, isSettled: true },
]

// Returns a transparent PNG of the drawn canvas in the start or the settled state.
async function captureStageAsync(browser, { width, height, scale, isSettled }) {
  const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: scale })
  try {
    await page.goto(`http://localhost:${PORT}`, { waitUntil: 'networkidle' })
    // A pointer move loads the scene without a scroll, so no move starts.
    await page.mouse.move(5, 5)
    await page.mouse.move(10, 10)
    // The start still stays until the canvas draws, so wait for the canvas first.
    await page.locator('.hero-stage canvas').waitFor({ timeout: WAIT_MS })
    await page.locator('.hero-stage img').waitFor({ state: 'detached', timeout: WAIT_MS })
    if (isSettled) {
      await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }))
      await page.locator('[data-scene="settled"]').waitFor({ timeout: WAIT_MS })
    }
    await page.addStyleTag({ content: 'html, body { background: transparent !important; }' })
    return await page.locator('.hero-stage canvas').screenshot({ omitBackground: true })
  } finally {
    await page.close()
  }
}

// Encodes the PNG as WebP in the browser. Takes the best quality that fits the size limit.
async function encodeWebpAsync(browser, png) {
  const page = await browser.newPage()
  try {
    for (const quality of WEBP_QUALITIES) {
      const dataUrl = await page.evaluate(async ({ source, webpQuality }) => {
        const image = new Image()
        image.src = source
        await image.decode()
        const canvas = Object.assign(document.createElement('canvas'), { width: 1600, height: 900 })
        canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height)
        return canvas.toDataURL('image/webp', webpQuality)
      }, { source: `data:image/png;base64,${png.toString('base64')}`, webpQuality: quality })
      const bytes = Buffer.from(dataUrl.split(',')[1], 'base64')
      if (bytes.length <= MAX_BYTES) return bytes
    }
    throw new Error(`no WebP quality gives ${MAX_BYTES} bytes or less`)
  } finally {
    await page.close()
  }
}

const server = await preview({ root: ROOT, preview: { port: PORT, strictPort: true } })
const browser = await chromium.launch()
try {
  fs.mkdirSync(STILLS_DIR, { recursive: true })
  await Promise.all(STILLS.map(async (still) => {
    const bytes = await encodeWebpAsync(browser, await captureStageAsync(browser, still))
    fs.writeFileSync(path.join(STILLS_DIR, still.file), bytes)
    console.log(`${still.file} ${bytes.length} bytes`)
  }))
} finally {
  await browser.close()
  await server.close()
}
