const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const browserModule = process.env.PLAYER_BROWSER_MODULE?.trim();

test("premium certificate print fits one A4 page in English and Hindi", { skip: !browserModule }, async (t) => {
  const fixtures = JSON.parse(execFileSync(process.env.CERTIFICATE_TEST_PYTHON || "python", [
    "-B", "-m", "certifications.certificate_layout_fixture",
  ], { cwd: root, encoding: "utf8", maxBuffer: 16 * 1024 * 1024 }));
  const { chromium } = require(browserModule);
  const browser = await chromium.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1123, height: 794 } });
  await page.route("**/*", (route) => route.abort());

  for (const [variant, languages] of Object.entries(fixtures)) {
    for (const [language, html] of Object.entries(languages)) {
      await t.test(`${variant}, ${language}`, async () => {
        await page.emulateMedia({ media: "print" });
        await page.setContent(html);
        await page.evaluate(async () => {
          await document.fonts.ready;
          await Promise.all([...document.images].map((image) => image.decode()));
        });
        assert.equal(await page.locator("html").getAttribute("lang"), language);
        assert.equal(await page.locator("h1").textContent(), "Certificate of Training Completion");
        assert.equal((await page.locator(".hindi-heading").textContent()).trim(), "प्रशिक्षण पूर्णता प्रमाणपत्र");

        const geometry = await page.evaluate(() => {
          const rect = (selector) => document.querySelector(selector).getBoundingClientRect();
          const credential = rect(".credential");
          const masthead = rect(".masthead");
          const record = rect(".record");
          const footer = rect(".end");
          const disclaimer = rect(".disclaimer");
          const overflow = [];
          for (const element of document.querySelectorAll(".recipient, .training-title, .details dd, .signature figcaption, .disclaimer")) {
            const bounds = element.getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(element);
            if (element.scrollWidth > element.clientWidth + 1 || [...range.getClientRects()].some((line) =>
              line.left < bounds.left - 1 || line.right > bounds.right + 1 ||
              line.top < bounds.top - 2 || line.bottom > bounds.bottom + 2)) {
              overflow.push(element.className || element.tagName);
            }
          }
          return {
            width: credential.width, height: credential.height, overflow,
            ordered: masthead.bottom <= record.top + 1 && record.bottom <= footer.top + 1 &&
              footer.bottom <= disclaimer.top + 1,
            disclaimerInsideFrame: disclaimer.bottom < credential.bottom - 20,
          };
        });
        assert.ok(Math.abs(geometry.width - 297 * 96 / 25.4) < 1);
        assert.ok(Math.abs(geometry.height - 210 * 96 / 25.4) < 1);
        assert.deepEqual(geometry.overflow, []);
        assert.ok(geometry.ordered, "certificate sections overlap");
        assert.ok(geometry.disclaimerInsideFrame, "disclaimer extends into certificate border");

        const pdf = (await page.pdf({ preferCSSPageSize: true, printBackground: true })).toString("latin1");
        assert.equal((pdf.match(/\/Type\s*\/Page\b/g) || []).length, 1, "print must have one page");
        assert.match(pdf, /\/ToUnicode\b/, "text must remain selectable");
      });
    }
  }
});
