const { test, expect } = require('@playwright/test');

// Synthetic fixture PIN from the verification harness. Not a household PIN.
const FIXTURE_PIN = '246801';

// Layout of the fixture home screen on main fd9adf2, before the phone-density
// override. Car and fine-pointer desktop must keep these boxes.
const MAIN_LAYOUT = {
  "car-1920x1080": {
    "htmlFs": "22px",
    "bodyFs": "22px",
    "h1": {
      "x": 374,
      "y": 116,
      "w": 941,
      "h": 58,
      "fs": "55px",
      "pad": "0px",
      "gap": "normal"
    },
    "title": {
      "x": 505,
      "y": 384,
      "w": 211,
      "h": 31,
      "fs": "26.125px",
      "pad": "0px",
      "gap": "normal"
    },
    "pct": {
      "x": 737,
      "y": 386,
      "w": 76,
      "h": 62,
      "fs": "44px",
      "pad": "0px",
      "gap": "normal"
    },
    "was": null,
    "tab": {
      "x": 20,
      "y": 121,
      "w": 289,
      "h": 77,
      "fs": "22px",
      "pad": "0px 22px",
      "gap": "18.7px"
    },
    "tabs": {
      "x": 0,
      "y": 0,
      "w": 330,
      "h": 1080,
      "fs": "22px",
      "pad": "27.5px 19.8px",
      "gap": "7.7px"
    },
    "topbar": {
      "x": 330,
      "y": 0,
      "w": 1590,
      "h": 105,
      "fs": "22px",
      "pad": "22px 44px 11px",
      "gap": "22px"
    },
    "content": {
      "x": 330,
      "y": 105,
      "w": 1590,
      "h": 615,
      "fs": "22px",
      "pad": "11px 44px 44px",
      "gap": "33px"
    },
    "cards": [
      {
        "h": 141,
        "w": 463,
        "t": "Algebra Fixture"
      },
      {
        "h": 141,
        "w": 463,
        "t": "English Fixture"
      }
    ]
  },
  "desk-1280": {
    "htmlFs": "16px",
    "bodyFs": "16px",
    "h1": {
      "x": 220,
      "y": 86,
      "w": 680,
      "h": 36,
      "fs": "34px",
      "pad": "0px",
      "gap": "normal"
    },
    "title": {
      "x": 290,
      "y": 269,
      "w": 252,
      "h": 24,
      "fs": "20px",
      "pad": "0px",
      "gap": "normal"
    },
    "pct": {
      "x": 290,
      "y": 321,
      "w": 58,
      "h": 48,
      "fs": "34px",
      "pad": "0px",
      "gap": "normal"
    },
    "was": null,
    "tab": {
      "x": 14,
      "y": 88,
      "w": 190,
      "h": 56,
      "fs": "16px",
      "pad": "0px 16px",
      "gap": "13.6px"
    },
    "tabs": {
      "x": 0,
      "y": 0,
      "w": 200,
      "h": 800,
      "fs": "16px",
      "pad": "20px 14.4px",
      "gap": "5.6px"
    },
    "topbar": {
      "x": 200,
      "y": 0,
      "w": 1080,
      "h": 78,
      "fs": "16px",
      "pad": "16px 32px 8px",
      "gap": "16px"
    },
    "content": {
      "x": 200,
      "y": 78,
      "w": 1080,
      "h": 480,
      "fs": "16px",
      "pad": "8px 20px 32px",
      "gap": "16px"
    },
    "cards": [
      {
        "h": 147,
        "w": 335,
        "t": "Algebra Fixture"
      },
      {
        "h": 147,
        "w": 335,
        "t": "English Fixture"
      }
    ]
  },
  "desk-1920": {
    "htmlFs": "16px",
    "bodyFs": "16px",
    "h1": {
      "x": 272,
      "y": 86,
      "w": 1208,
      "h": 36,
      "fs": "34px",
      "pad": "0px",
      "gap": "normal"
    },
    "title": {
      "x": 352,
      "y": 270,
      "w": 434,
      "h": 24,
      "fs": "20px",
      "pad": "0px",
      "gap": "normal"
    },
    "pct": {
      "x": 798,
      "y": 270,
      "w": 58,
      "h": 48,
      "fs": "34px",
      "pad": "0px",
      "gap": "normal"
    },
    "was": null,
    "tab": {
      "x": 14,
      "y": 88,
      "w": 210,
      "h": 56,
      "fs": "16px",
      "pad": "0px 16px",
      "gap": "13.6px"
    },
    "tabs": {
      "x": 0,
      "y": 0,
      "w": 240,
      "h": 1080,
      "fs": "16px",
      "pad": "20px 14.4px",
      "gap": "5.6px"
    },
    "topbar": {
      "x": 240,
      "y": 0,
      "w": 1680,
      "h": 78,
      "fs": "16px",
      "pad": "16px 32px 8px",
      "gap": "16px"
    },
    "content": {
      "x": 240,
      "y": 78,
      "w": 1680,
      "h": 430,
      "fs": "16px",
      "pad": "8px 32px 32px",
      "gap": "24px"
    },
    "cards": [
      {
        "h": 97,
        "w": 599,
        "t": "Algebra Fixture"
      },
      {
        "h": 97,
        "w": 599,
        "t": "English Fixture"
      }
    ]
  }
};

async function unlock(page) {
  await page.goto('/');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();
  await expect(page.getByRole('heading', { name: 'Current standing' })).toBeVisible();
}

async function layoutFingerprint(page) {
  return page.evaluate(() => {
    const box = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return {
        x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
        fs: s.fontSize, pad: s.padding, gap: s.gap,
      };
    };
    const cards = [...document.querySelectorAll('.class-card')].map((el) => {
      const r = el.getBoundingClientRect();
      return { h: Math.round(r.height), w: Math.round(r.width), t: el.querySelector('h3')?.textContent?.trim() };
    });
    return {
      htmlFs: getComputedStyle(document.documentElement).fontSize,
      bodyFs: getComputedStyle(document.body).fontSize,
      h1: box('.page-head h1'),
      title: box('.class-card h3'),
      pct: box('.cc-pct'),
      was: box('.cc-was'),
      tab: box('.tab'),
      tabs: box('.tabs'),
      topbar: box('.topbar'),
      content: box('.content'),
      cards,
    };
  });
}

const UNCHANGED = [
  { name: 'car-1920x1080', width: 1920, height: 1080, hasTouch: true },
  { name: 'desk-1280', width: 1280, height: 800, hasTouch: false },
  { name: 'desk-1920', width: 1920, height: 1080, hasTouch: false },
];

for (const view of UNCHANGED) {
  test.describe(view.name, () => {
    test.use({ hasTouch: view.hasTouch, viewport: { width: view.width, height: view.height } });
    test(`stays pixel-identical to main at ${view.name}`, async ({ page }) => {
      await unlock(page);
      expect(await layoutFingerprint(page)).toEqual(MAIN_LAYOUT[view.name]);
    });
  });
}

const PHONES = [
  { name: 'phone-390x844', width: 390, height: 844 },
  { name: 'phone-320x700', width: 320, height: 700 },
];

for (const phone of PHONES) {
  test.describe(phone.name, () => {
    test.use({ hasTouch: true, viewport: { width: phone.width, height: phone.height } });
    test(`phone targets are at least 44px and text is at least 15px at ${phone.name}`, async ({ page }) => {
      await unlock(page);
      const tabs = ['home', 'upcoming', 'done', 'help'];
      for (const tab of tabs) {
        await page.locator(`#tabNav [data-tab="${tab}"]`).click();
        const report = await page.evaluate((tabName) => {
          const short = [];
          const small = [];
          const seen = new Set();
          for (const el of document.querySelectorAll('button, a, input, select, textarea, [role="button"]')) {
            const s = getComputedStyle(el);
            if (s.display === 'none' || s.visibility === 'hidden') continue;
            const r = el.getBoundingClientRect();
            if (r.width < 1 || r.height < 1) continue;
            if (r.height < 44) {
              short.push({ cls: String(el.className).slice(0, 80), text: (el.innerText || '').trim().slice(0, 40), h: Math.round(r.height) });
            }
          }
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          let node;
          while ((node = walker.nextNode())) {
            if (!node.nodeValue || !node.nodeValue.trim()) continue;
            const el = node.parentElement;
            if (!el || seen.has(el)) continue;
            seen.add(el);
            const s = getComputedStyle(el);
            if (s.display === 'none' || s.visibility === 'hidden') continue;
            const r = el.getBoundingClientRect();
            if (r.width < 1 || r.height < 1) continue;
            const fs = parseFloat(s.fontSize);
            if (fs < 14.99) small.push({ cls: String(el.className).slice(0, 60), text: node.nodeValue.trim().slice(0, 30), fs });
          }
          const sa = document.getElementById('scrollArea');
          return {
            short,
            small,
            docOverflow: document.documentElement.scrollWidth - window.innerWidth,
            scrollOverflow: sa ? sa.scrollWidth - sa.clientWidth : 0,
          };
        }, tab);
        expect(report.short, `short controls on ${tab}`).toEqual([]);
        expect(report.small, `text under 15px on ${tab}`).toEqual([]);
        expect(report.docOverflow, `horizontal overflow on ${tab}`).toBeLessThanOrEqual(1);
        expect(report.scrollOverflow, `scroll overflow on ${tab}`).toBeLessThanOrEqual(1);
      }
      await page.locator('#tabNav [data-tab="home"]').click();
      await page.locator('.class-card').first().click();
      await expect(page.locator('#glanceDrawer')).toHaveClass(/open/);
      const history = page.locator('.glance-history');
      await expect(history).toBeVisible();
      const historyBox = await history.boundingBox();
      expect(historyBox.height).toBeGreaterThanOrEqual(44);
      const sheet = await page.evaluate(() => {
        const short = [];
        for (const el of document.querySelectorAll('#glanceDrawer button, #glanceDrawer a')) {
          const s = getComputedStyle(el);
          if (s.display === 'none' || s.visibility === 'hidden') continue;
          const r = el.getBoundingClientRect();
          if (r.width < 1 || r.height < 1) continue;
          if (r.height < 44) short.push({ cls: String(el.className).slice(0, 80), h: Math.round(r.height) });
        }
        return short;
      });
      expect(sheet, 'short controls in the class sheet').toEqual([]);
    });
  });
}
