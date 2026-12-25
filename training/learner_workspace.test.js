const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const browserModule = process.env.PLAYER_BROWSER_MODULE?.trim();
const screenshotDir = process.env.LEARNER_SCREENSHOT_DIR?.trim();

function loadAsset(urlPath) {
  if (urlPath.startsWith("/static/accounts/")) {
    return path.join(root, "accounts", urlPath.replace("/static/", "static/"));
  }
  if (urlPath.startsWith("/static/training/")) {
    return path.join(root, "training", urlPath.replace("/static/", "static/"));
  }
  return null;
}

test("learner workspace puts video left, scrollable module sidebar right, and collapses cleanly", { skip: !browserModule }, async (t) => {
  const { chromium } = require(browserModule);
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const context = await browser.newContext();
  const page = await context.newPage();
  const origin = "https://learner-workspace.test";
  let html = "";

  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin && url.pathname === "/") {
      return route.fulfill({ body: html, contentType: "text/html; charset=utf-8" });
    }
    if (url.origin === origin) {
      const asset = loadAsset(url.pathname);
      if (asset && fs.existsSync(asset)) {
        // Stub playback.js so offline test never attempts video session POSTs.
        if (url.pathname.endsWith("/playback.js")) {
          return route.fulfill({ body: "/* stubbed for layout test */", contentType: "application/javascript" });
        }
        return route.fulfill({ path: asset });
      }
    }
    return route.abort();
  });

  if (screenshotDir) fs.mkdirSync(screenshotDir, { recursive: true });

  const render = (language, theme) => {
    html = execFileSync(
      process.env.LEARNER_TEST_PYTHON || "python",
      ["-B", "-m", "training.learner_workspace_fixture", language, theme],
      { cwd: root, encoding: "utf8" },
    );
  };

  for (const [language, theme] of [["en", "light"], ["en", "dark"], ["hi", "light"]]) {
    await t.test(`desktop 1440x900 (${language}, ${theme}) independent sidebar scroll`, async () => {
      render(language, theme);
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.emulateMedia({ colorScheme: theme });
      await page.goto(origin);
      await page.evaluate(() => document.fonts.ready);

      const metrics = await page.evaluate(() => {
        const lessonCol = document.querySelector(".learning-lesson-column");
        const sidebar = document.querySelector(".learning-curriculum");
        const player = document.querySelector("#video-player");
        const style = getComputedStyle(sidebar);
        const mod1 = document.querySelector(".learning-module-group");
        const mod1Items = [...mod1.querySelectorAll("ol > li")];
        const lastItemIsQuiz = mod1Items.at(-1)?.classList.contains("learning-quiz-item") ?? false;
        const allPrevLessons = mod1Items.slice(0, -1).every((li) => !li.classList.contains("learning-quiz-item"));
        const coverageLabel = document.querySelector(".video-coverage-card .coverage-meta label");
        const coverageResume = document.querySelector(".video-coverage-card .coverage-meta .muted");
        const coverageCard = document.querySelector(".video-coverage-card");
        const parseRgb = (value) => value.match(/\d+/g).slice(0, 3).map(Number);
        const relLum = ([r, g, b]) => {
          const toLin = (c) => {
            const s = c / 255;
            return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
          };
          return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b);
        };
        const contrast = (fg, bg) => {
          const [l1, l2] = [relLum(parseRgb(fg)), relLum(parseRgb(bg))].sort((a, b) => b - a);
          return (l1 + 0.05) / (l2 + 0.05);
        };
        const cardBg = getComputedStyle(coverageCard).backgroundColor;
        return {
          lessonRect: lessonCol.getBoundingClientRect().toJSON(),
          sidebarRect: sidebar.getBoundingClientRect().toJSON(),
          playerRect: player.getBoundingClientRect().toJSON(),
          overflowY: style.overflowY,
          overscrollY: style.overscrollBehaviorY,
          position: style.position,
          scrollHeight: sidebar.scrollHeight,
          clientHeight: sidebar.clientHeight,
          pageOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          hasDetachedOverview: Boolean(document.querySelector("#assignment-overview-heading")),
          hasDetachedAssessments: Boolean(document.querySelector("#assignment-assessments-heading")),
          hasDisclosure: Boolean(document.querySelector(".assignment-meta-disclosure")),
          lastItemIsQuiz,
          allPrevLessons,
          sidebarHeading: sidebar.querySelector(".learning-curriculum-heading h2")?.textContent.trim(),
          coverageLabelContrast: contrast(getComputedStyle(coverageLabel).color, cardBg),
          coverageResumeContrast: contrast(getComputedStyle(coverageResume).color, cardBg),
          theme: document.documentElement.getAttribute("data-theme"),
        };
      });

      assert.equal(metrics.theme, theme);
      assert.ok(metrics.lessonRect.right <= metrics.sidebarRect.left + 1, "lesson column must sit strictly left of sidebar");
      assert.equal(metrics.position, "sticky");
      assert.equal(metrics.overflowY, "auto");
      assert.equal(metrics.overscrollY, "contain");
      assert.ok(metrics.scrollHeight > metrics.clientHeight, "sidebar must overflow so it scrolls independently");
      assert.ok(metrics.pageOverflow <= 1, `unexpected horizontal overflow: ${metrics.pageOverflow}`);
      assert.equal(metrics.hasDetachedOverview, false);
      assert.equal(metrics.hasDetachedAssessments, false);
      assert.equal(metrics.hasDisclosure, true);
      assert.equal(metrics.lastItemIsQuiz, true, "module quiz must appear after module lessons");
      assert.equal(metrics.allPrevLessons, true);
      assert.ok(metrics.coverageLabelContrast >= 4.5, `coverage label contrast too low: ${metrics.coverageLabelContrast.toFixed(2)}`);
      assert.ok(metrics.coverageResumeContrast >= 4.5, `coverage resume contrast too low: ${metrics.coverageResumeContrast.toFixed(2)}`);
      if (language === "hi") {
        assert.equal(metrics.sidebarHeading, "पाठ्यक्रम मॉड्यूल");
      } else {
        assert.equal(metrics.sidebarHeading, "Course modules");
      }

      if (screenshotDir) {
        await page.screenshot({ path: path.join(screenshotDir, `learner_desktop_${language}_${theme}.png`) });
      }

      // Scroll sidebar with a real wheel gesture and confirm the window and video player do not move.
      const beforeScroll = await page.evaluate(() => ({
        windowY: window.scrollY,
        playerTop: document.querySelector("#video-player").getBoundingClientRect().top,
        sidebarTop: document.querySelector(".learning-curriculum").scrollTop,
      }));
      await page.mouse.move(metrics.sidebarRect.left + metrics.sidebarRect.width / 2, metrics.sidebarRect.top + 120);
      await page.mouse.wheel(0, 600);
      await page.waitForTimeout(200);
      const afterWheel = await page.evaluate(() => ({
        windowY: window.scrollY,
        playerTop: document.querySelector("#video-player").getBoundingClientRect().top,
        sidebarTop: document.querySelector(".learning-curriculum").scrollTop,
      }));
      assert.ok(afterWheel.sidebarTop > beforeScroll.sidebarTop, "wheel inside sidebar must scroll sidebar");
      assert.equal(afterWheel.windowY, beforeScroll.windowY, "sidebar scroll must not move window");
      assert.ok(Math.abs(afterWheel.playerTop - beforeScroll.playerTop) <= 1, "sidebar scroll must not move video player");

      // Scroll to the very bottom of the sidebar and emit another wheel event to confirm overscroll containment.
      await page.evaluate(() => {
        const sidebar = document.querySelector(".learning-curriculum");
        sidebar.scrollTop = sidebar.scrollHeight;
      });
      await page.mouse.wheel(0, 600);
      await page.waitForTimeout(150);
      const afterBottomWheel = await page.evaluate(() => ({
        windowY: window.scrollY,
        playerTop: document.querySelector("#video-player").getBoundingClientRect().top,
      }));
      assert.equal(afterBottomWheel.windowY, 0, "overscroll-behavior: contain must stop window scroll at sidebar bottom");
      assert.ok(Math.abs(afterBottomWheel.playerTop - beforeScroll.playerTop) <= 1);

      if (screenshotDir && language === "en" && theme === "light") {
        await page.screenshot({ path: path.join(screenshotDir, "learner_desktop_scrolled.png") });
        await page.evaluate(() => {
          document.querySelector(".learning-curriculum").scrollTop = 0;
          window.scrollTo(0, document.body.scrollHeight);
        });
        await page.waitForTimeout(150);
        await page.screenshot({ path: path.join(screenshotDir, "learner_desktop_footer.png") });
      }
    });
  }

  for (const width of [1024, 768, 390, 320]) {
    await t.test(`responsive ${width}px stacks lesson above sidebar with no overflow`, async () => {
      render("en", "light");
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ colorScheme: "light" });
      await page.goto(origin);
      await page.evaluate(() => document.fonts.ready);

      const layout = await page.evaluate(() => {
        const lessonCol = document.querySelector(".learning-lesson-column");
        const sidebar = document.querySelector(".learning-curriculum");
        const style = getComputedStyle(sidebar);
        return {
          lessonRect: lessonCol.getBoundingClientRect().toJSON(),
          sidebarRect: sidebar.getBoundingClientRect().toJSON(),
          position: style.position,
          overflowY: style.overflowY,
          pageOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        };
      });
      assert.ok(layout.lessonRect.bottom <= layout.sidebarRect.top + 1, "lesson must appear above sidebar on narrow screens");
      assert.equal(layout.position, "static");
      assert.equal(layout.overflowY, "visible");
      assert.ok(layout.pageOverflow <= 1, `horizontal overflow at ${width}px: ${layout.pageOverflow}`);

      if (screenshotDir && width === 390) {
        await page.screenshot({ path: path.join(screenshotDir, "learner_mobile_en.png") });
      }
    });
  }
});
