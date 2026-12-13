import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { chromium } from "playwright";

const root = new URL("../frontend/", import.meta.url);
const [html, css, js] = await Promise.all([
  readFile(new URL("index.html", root), "utf8"),
  readFile(new URL("style.css", root), "utf8"),
  readFile(new URL("app.js", root), "utf8"),
]);

const server = createServer((req, res) => {
  const path = new URL(req.url || "/", "http://127.0.0.1").pathname;
  const assets = {
    "/": ["text/html; charset=utf-8", html],
    "/static/style.css": ["text/css; charset=utf-8", css],
    "/static/app.js": ["text/javascript; charset=utf-8", js],
  };
  if (path === "/api/health") {
    res.writeHead(503, { "content-type": "application/json" });
    res.end(JSON.stringify({ status: "unavailable", detail: "isolated browser smoke" }));
    return;
  }
  if (assets[path]) {
    res.writeHead(200, { "content-type": assets[path][0] });
    res.end(assets[path][1]);
    return;
  }
  res.writeHead(404);
  res.end("Not found");
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const address = server.address();
const browser = await chromium.launch({ headless: true });
const failures = [];
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.on("pageerror", (error) => failures.push(error.message));
  await page.goto(`http://127.0.0.1:${address.port}/`, { waitUntil: "networkidle" });

  for (const id of ["market", "symbolSelect", "scan", "openPositions", "livePortfolioChart", "marketChart"]) {
    assert.equal(await page.locator(`#${id}`).count(), 1, `Missing dashboard element #${id}`);
  }
  assert.equal(await page.locator("#market option").count() > 0, true, "Market selector has no options");
  assert.equal(await page.locator("#symbolSelect option").count() > 0, true, "Instrument selector has no options");

  for (const width of [390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.waitForTimeout(100);
    const dimensions = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth,
    }));
    assert.ok(dimensions.content <= dimensions.viewport + 2,
      `Horizontal overflow at ${width}px: ${JSON.stringify(dimensions)}`);
  }

  assert.deepEqual(failures, [], `Uncaught browser errors: ${failures.join("; ")}`);
  console.log("Dashboard browser smoke passed: core controls, charts, selectors, 390/768/1440px layouts, no uncaught JS errors.");
} finally {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}
