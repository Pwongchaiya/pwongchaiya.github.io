// Browser checks for the Scene A hero: the settled still cases, and the scene at 360 and 1280 px.
// Each case opens its own browser and closes it. A case that throws or returns false fails, with one reason line on stderr.
import path from 'node:path';
import { chromium } from 'playwright';

const PAGE_TIMEOUT_MS = 30000;
const STILL_VIEWPORT = { width: 1280, height: 800 };
const SCENE_VIEWPORT_HEIGHT = 1000;
const SCENE_WIDTHS = [360, 1280];
const STILL_PATH_SUFFIX = '/stills/hero-still.webp';
// The block queue makes a jump to the bottom take about 4.8 s. Without the queue it takes about 2.4 s.
const MIN_SETTLE_MS = 4500;

// Writes one reason line to stderr.
function reportReason(label, message) {
  process.stderr.write(`${label}: ${message}\n`);
}

// True for a scene request: the URL path contains "scene", in any case.
function isSceneRequestUrl(url) {
  return /scene/i.test(new URL(url).pathname);
}

// Runs one case. A throw or a false result fails the case. Returns true only when the case passes.
async function runCaseAsync(label, caseAsync) {
  try {
    if (await caseAsync()) return true;
    reportReason(label, 'check did not pass');
    return false;
  } catch (err) {
    // Playwright adds a call log after the first line. Only the first line is kept.
    reportReason(label, String(err?.message ?? err).split('\n')[0]);
    return false;
  }
}

// Opens a page with the 30 s time limit. The caller closes the browser.
async function openPageAsync(browser, pageOptions) {
  const page = await browser.newPage(pageOptions);
  page.setDefaultTimeout(PAGE_TIMEOUT_MS);
  return page;
}

// Scrolls to the bottom. The scene loads on the first input, and a scroll counts.
async function scrollToBottomAsync(page) {
  await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
}

// True when the still shows: it has loaded and is visible, its file is the hero still, and no 3D canvas is in the scene.
async function hasSettledStillAsync(page) {
  await page.locator('[data-scene="still"]').waitFor();
  await page.waitForFunction(() => {
    const image = document.querySelector('.hero-stage img');
    return image?.complete === true && image.naturalWidth > 0;
  });
  const still = page.locator('.hero-stage img');
  const isStillVisible = await still.isVisible();
  const stillSource = await still.evaluate((image) => image.currentSrc);
  const canvasCount = await page.locator('.hero-scene canvas').count();
  return isStillVisible && stillSource.endsWith(STILL_PATH_SUFFIX) && canvasCount === 0;
}

// Runs in the page. Only the first webgl2 context works, so the WebGL test passes and three.js fails.
function refuseLaterWebglContexts() {
  const getContext = HTMLCanvasElement.prototype.getContext;
  let webglRequestCount = 0;
  HTMLCanvasElement.prototype.getContext = function (contextType, ...options) {
    if (contextType !== 'webgl2') return getContext.call(this, contextType, ...options);
    webglRequestCount += 1;
    if (webglRequestCount === 1) return getContext.call(this, contextType, ...options);
    window.hasRefusedWebgl = true;
    return null;
  };
}

// The renderer fails to start: the heading stays and the still must show.
async function checkStillNoRendererAsync(previewUrl) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await openPageAsync(browser, { viewport: STILL_VIEWPORT });
    await page.addInitScript(refuseLaterWebglContexts);
    await page.goto(previewUrl);
    await scrollToBottomAsync(page);
    const isStillSettled = await hasSettledStillAsync(page);
    const isHeadingVisible = await page.locator('h1').isVisible();
    return isStillSettled && isHeadingVisible && (await page.evaluate(() => window.hasRefusedWebgl === true));
  } finally {
    await browser.close().catch(() => {});
  }
}

// No WebGL: the browser has no 3D APIs, so the still must show.
async function checkStillNoApisAsync(previewUrl) {
  const browser = await chromium.launch({ headless: true, args: ['--disable-3d-apis'] });
  try {
    const page = await openPageAsync(browser, { viewport: STILL_VIEWPORT });
    await page.goto(previewUrl);
    await scrollToBottomAsync(page);
    return await hasSettledStillAsync(page);
  } finally {
    await browser.close().catch(() => {});
  }
}

// Both ways that WebGL can be missing: no 3D APIs, and a renderer that fails to start.
async function checkStillNoWebglAsync(previewUrl) {
  return (await checkStillNoApisAsync(previewUrl)) && (await checkStillNoRendererAsync(previewUrl));
}

// Reduced motion: the still must show, no scene request may happen, and a full-page screenshot is saved.
async function checkStillReducedMotionAsync(previewUrl, checksDir) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await openPageAsync(browser, { viewport: STILL_VIEWPORT, reducedMotion: 'reduce' });
    let sceneRequestCount = 0;
    page.on('request', (request) => {
      if (isSceneRequestUrl(request.url())) sceneRequestCount += 1;
    });
    await page.goto(previewUrl);
    await scrollToBottomAsync(page);
    await page.evaluate(() => new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    }));
    await page.waitForLoadState('networkidle');
    const isStillSettled = await hasSettledStillAsync(page);
    await page.screenshot({ path: path.join(checksDir, 'scene-a-reduced.png'), fullPage: true });
    return isStillSettled && sceneRequestCount === 0;
  } finally {
    await browser.close().catch(() => {});
  }
}

// Blocked: every scene request is aborted. The still must show, and at least one request must be aborted.
async function checkStillBlockedAsync(previewUrl) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await openPageAsync(browser, { viewport: STILL_VIEWPORT });
    let abortedRequestCount = 0;
    await page.route('**/*', async (route) => {
      if (isSceneRequestUrl(route.request().url())) {
        abortedRequestCount += 1;
        await route.abort();
      } else {
        await route.continue();
      }
    });
    await page.goto(previewUrl);
    await scrollToBottomAsync(page);
    const isStillSettled = await hasSettledStillAsync(page);
    return isStillSettled && abortedRequestCount >= 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

// Reduced motion on after load shows the still with no reload. Off again brings the canvas back at its start state.
async function followsReducedMotionChangeAsync(page) {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const isStillSettled = await hasSettledStillAsync(page);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.locator('.hero-stage canvas').waitFor();
  await page.locator('.hero-stage img').waitFor({ state: 'detached' });
  await page.locator('[data-scene="start"]').waitFor();
  return isStillSettled;
}

// Reduced motion on at load, then off with no input: the change counts as the first input, so the canvas loads.
async function loadsSceneOnMotionChangeAsync(browser, previewUrl, width) {
  const page = await openPageAsync(browser, {
    viewport: { width, height: SCENE_VIEWPORT_HEIGHT },
    reducedMotion: 'reduce',
  });
  await page.goto(previewUrl, { waitUntil: 'networkidle' });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.locator('.hero-stage canvas').waitFor();
  return true;
}

// Scene at one width: the stage is empty at load, a pointer move loads it, scrolling changes the canvas, and the page does not scroll sideways.
// After a jump to the bottom the blocks lock in a queue. Then the reduced motion setting changes.
async function checkSceneAWidthAsync(previewUrl, checksDir, width) {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await openPageAsync(browser, { viewport: { width, height: SCENE_VIEWPORT_HEIGHT } });
    let sceneRequestCount = 0;
    page.on('request', (request) => {
      if (isSceneRequestUrl(request.url())) sceneRequestCount += 1;
    });
    await page.goto(previewUrl, { waitUntil: 'networkidle' });
    const hasEmptyStageAtLoad =
      (await page.locator('.hero-stage img').count()) === 0 && sceneRequestCount === 0;
    await page.mouse.move(5, 5);
    await page.mouse.move(10, 10);
    await page.locator('.hero-stage :is(img, canvas)').first().waitFor();
    const canvas = page.locator('.hero-stage canvas');
    // The start still stays until the canvas draws, so wait for the canvas first.
    await canvas.waitFor();
    await page.locator('.hero-stage img').waitFor({ state: 'detached' });
    const before = await canvas.screenshot();
    const jumpedAtMs = Date.now();
    await scrollToBottomAsync(page);
    await page.locator('[data-scene="settled"]').waitFor();
    const settleMs = Date.now() - jumpedAtMs;
    if (settleMs < MIN_SETTLE_MS) reportReason(`scene-a ${width}`, `settled after ${settleMs} ms`);
    const after = await canvas.screenshot();
    await page.screenshot({ path: path.join(checksDir, `scene-a-${width}.png`) });
    const ariaHidden = await canvas.getAttribute('aria-hidden');
    const hasNoHorizontalScroll = await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
    );
    const hasFollowedMotionChange =
      (await followsReducedMotionChangeAsync(page)) && (await loadsSceneOnMotionChangeAsync(browser, previewUrl, width));
    return (
      hasEmptyStageAtLoad && !before.equals(after) && ariaHidden === 'true' && hasNoHorizontalScroll &&
      settleMs >= MIN_SETTLE_MS && hasFollowedMotionChange
    );
  } finally {
    await browser.close().catch(() => {});
  }
}

// Runs the three still cases at once. Returns how many pass, from 0 to 3.
export async function runStillChecksAsync(previewUrl, checksDir) {
  const outcomes = await Promise.all([
    runCaseAsync('still no-webgl', () => checkStillNoWebglAsync(previewUrl)),
    runCaseAsync('still reduced-motion', () => checkStillReducedMotionAsync(previewUrl, checksDir)),
    runCaseAsync('still blocked', () => checkStillBlockedAsync(previewUrl)),
  ]);
  return outcomes.filter(Boolean).length;
}

// Runs one scene case per width at once. Returns how many pass, from 0 to 2.
export async function runSceneAChecksAsync(previewUrl, checksDir) {
  const outcomes = await Promise.all(
    SCENE_WIDTHS.map((width) =>
      runCaseAsync(`scene-a ${width}`, () => checkSceneAWidthAsync(previewUrl, checksDir, width)),
    ),
  );
  return outcomes.filter(Boolean).length;
}
