const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const browserModule = process.env.PLAYER_BROWSER_MODULE?.trim();

test("website builder preserves and submits required quiz choices", { skip: !browserModule }, async (t) => {
  const { chromium } = require(browserModule);
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());

  for (const language of ["en", "hi"]) {
    await t.test(language, async () => {
      const page = await browser.newPage();
      try {
        await page.route("**/*", route => route.abort());
        const html = execFileSync(process.env.BUILDER_TEST_PYTHON || "python",
          ["-B", "-m", "training.builder_quiz_fixture", language], { cwd: root, encoding: "utf8" });
        await page.setContent(html);
        await page.addScriptTag({ path: path.join(root, "training/static/training/builder.js") });
        const modules = page.locator("#builder-modules-list > [data-module-card]");
        const existing = modules.nth(0).locator('[data-quiz-field="is_required"]');
        const added = modules.nth(1).locator('[data-quiz-field="is_required"]');
        assert.equal(await existing.isChecked(), true);
        assert.equal(await added.isChecked(), false);
        await modules.nth(1).locator("[data-toggle-module-quiz]").click();
        assert.equal(await added.isVisible(), true);
        const quizLabel = language === "hi" ? "मॉड्यूल प्रश्नोत्तरी" : "Module quiz";
        assert.equal(await modules.nth(1).getByText(quizLabel, { exact: true }).count(), 1);
        const label = language === "hi" ? "अनिवार्य मॉड्यूल प्रश्नोत्तरी" : "Required module quiz";
        assert.equal(await modules.nth(1).getByText(label, { exact: true }).count(), 1);
        await existing.uncheck();
        await added.check();
        const payload = await page.evaluate(() => {
          const form = document.getElementById("course-builder-form");
          form.addEventListener("submit", event => event.preventDefault(), { once: true });
          form.requestSubmit(form.querySelector('button[value="save_draft"]'));
          return JSON.parse(document.getElementById("builder-payload-input").value);
        });
        assert.equal(payload.modules[0].quiz.id, 1);
        assert.equal(payload.modules[0].quiz.is_required, false);
        assert.equal(payload.modules[1].quiz.is_required, true);
        assert.equal(payload.final_assessment.is_required, true);
      } finally {
        await page.close();
      }
    });
  }
});
