const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const browserModule = process.env.PLAYER_BROWSER_MODULE?.trim();

test("calendar keeps seven aligned, readable columns at desktop and mobile widths", { skip: !browserModule }, async (t) => {
  const { chromium } = require(browserModule);
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage();
  const origin = "https://calendar-layout.test";
  let html;
  // Serve only the rendered fixture and real local assets, without an HTTP server.
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin && url.pathname === "/") {
      return route.fulfill({ body: html, contentType: "text/html; charset=utf-8" });
    }
    if (url.origin === origin && url.pathname.startsWith("/static/accounts/")) {
      const asset = path.join(root, "accounts", url.pathname.replace("/static/", "static/"));
      if (fs.existsSync(asset)) return route.fulfill({ path: asset });
    }
    return route.abort();
  });

  for (const language of ["en", "hi"]) {
    html = execFileSync(process.env.CALENDAR_TEST_PYTHON || "python", ["-B", "-m", "training.calendar_layout_fixture", language], {
      cwd: root, encoding: "utf8",
    });
    for (const theme of ["light", "dark"]) {
      for (const width of [1440, 1024, 768, 390, 320]) {
        await t.test(`${language}, ${theme}, ${width}px`, async () => {
          await page.setViewportSize({ width, height: 900 });
          await page.emulateMedia({ colorScheme: theme });
          await page.goto(origin);
          await page.evaluate(() => document.fonts.ready);
          assert.equal(await page.locator("html").getAttribute("lang"), language);
          assert.equal(await page.locator("html").getAttribute("data-theme"), theme);

          const geometry = await page.locator(".table-scroll table").evaluate((table) => {
            const rect = (element) => element.getBoundingClientRect();
            const headers = [...table.tHead.rows[0].cells];
            const rows = [...table.tBodies[0].rows];
            const region = table.parentElement;
            const issues = [];
            for (const row of [table.tHead.rows[0], ...rows]) {
              const cells = [...row.cells];
              if (cells.length !== 7) issues.push("row does not have seven cells");
              const dates = cells.map((cell) => cell.querySelector("time")).filter(Boolean);
              if (dates.some((day) => Math.abs(rect(day).top - rect(dates[0]).top) > 1)) {
                issues.push("date numbers are vertically misaligned");
              }
              for (const [index, cell] of cells.entries()) {
                const bounds = rect(cell);
                if (Math.abs(bounds.left - rect(headers[index]).left) > 1 ||
                    Math.abs(bounds.width - rect(headers[index]).width) > 1) issues.push("cell/header misalignment");
                const day = cell.querySelector("time");
                if (day && (new Date(day.dateTime).getUTCDay() + 6) % 7 !== index) issues.push("date is under the wrong weekday");
                if (cell.scrollWidth > cell.clientWidth + 1) issues.push("cell overflows");
                for (const element of cell.matches("th") ? [cell] : cell.querySelectorAll("time, strong, .muted")) {
                  const range = document.createRange();
                  range.selectNodeContents(element);
                  const lines = [...range.getClientRects()];
                  if (lines.some((line) => line.left < bounds.left - 1 || line.right > bounds.right + 1 ||
                      line.top < bounds.top - 1 || line.bottom > bounds.bottom + 1)) issues.push(`text overflows: ${element.textContent}`);
                  if (element.matches("time") && lines.length !== 1) issues.push("date number wraps");
                }
              }
            }
            const dates = [...table.querySelectorAll("time")].map((day) => day.dateTime);
            const widths = headers.map((header) => rect(header).width);
            const regionWidth = region.clientWidth;
            region.scrollLeft = region.scrollWidth;
            return {
              headings: headers.map((header) => header.textContent.trim()), widths, issues, dates,
              eventDates: [...table.querySelectorAll("td li")].map((event) =>
                event.closest("td").querySelector("time").dateTime),
              statusText: table.querySelector("td li .muted").textContent,
              titleWraps: [...table.querySelectorAll("td strong")].every((title) =>
                rect(title).height > parseFloat(getComputedStyle(title).lineHeight)),
              headerBackground: getComputedStyle(headers[0]).backgroundColor,
              headerForeground: getComputedStyle(headers[0]).color,
              pageOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
              regionWidth, scrollWidth: region.scrollWidth, scrollLeft: region.scrollLeft,
              lastColumnVisible: rect(headers[6]).right <= rect(region).right + 1,
            };
          });
          assert.equal(geometry.widths.length, 7);
          assert.ok(Math.max(...geometry.widths) - Math.min(...geometry.widths) <= 1, `unequal weekday widths: ${geometry.widths}`);
          assert.ok(Math.min(...geometry.widths) >= 80, "weekday columns must remain readable");
          assert.deepEqual(geometry.issues, []);
          assert.deepEqual(geometry.dates, Array.from({ length: 31 }, (_, index) => `2026-12-${String(index + 1).padStart(2, "0")}`));
          assert.deepEqual(geometry.eventDates, ["2026-12-31", "2026-12-31"]);
          assert.ok(geometry.titleWraps, "long event titles must wrap");
          assert.notEqual(geometry.headerBackground, geometry.headerForeground);
          if (language === "en") {
            assert.deepEqual(geometry.headings, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]);
            assert.match(geometry.statusText, /Assignment deadline.*In progress/s);
          } else {
            assert.ok(geometry.headings.every((heading) => /\p{Script=Devanagari}/u.test(heading)));
            assert.match(geometry.statusText, /\p{Script=Devanagari}.*·.*\p{Script=Devanagari}/u);
          }
          assert.ok(geometry.pageOverflow <= 1, "calendar must not overflow the page");
          if (width === 1440) {
            assert.ok(geometry.scrollWidth <= geometry.regionWidth + 1, "wide calendars should fit without scrolling");
          } else if (width <= 390) {
            assert.ok(geometry.scrollWidth > geometry.regionWidth && geometry.scrollLeft > 0, "narrow calendars must scroll within their region");
          }
          assert.ok(geometry.lastColumnVisible, "Sunday must be reachable");
        });
      }
    }
  }
});
