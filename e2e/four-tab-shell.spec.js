const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

// Synthetic fixture PIN from the verification harness. Not a household PIN.
const FIXTURE_PIN = '246801';
const ARTIFACT_DIR = '/opt/cursor/artifacts';

const SYNTHETIC_LATEST = {
  last_updated: '2026-12-13T16:48:00-08:00',
  summer_break: false,
  school_session: {
    term_label: 'Q2 · 18 days left',
    first_day: '2026-08-18',
    last_day: '2027-06-04',
    quarters: {
      q1_end: '2026-10-16',
      q2_end: '2026-12-18',
      q3_end: '2027-03-19',
      q4_end: '2027-06-04',
    },
  },
  students: [
    {
      sn: '1001',
      name: 'Student 1',
      since_yesterday: 'Physics dropped 3.0 points after Quiz 3.',
      classes: [
        { period: 1, course_name: 'English 10', teacher: 'Teacher A', percent: '93', mark: 'A' },
        { period: 2, course_name: 'Biology', teacher: 'Teacher B', percent: '91', mark: 'A-' },
        { period: 3, course_name: 'History', teacher: 'Teacher C', percent: '88', mark: 'B+' },
        { period: 4, course_name: 'Physics', teacher: 'Teacher D', percent: '84', mark: 'B' },
        { period: 5, course_name: 'Algebra 2', teacher: 'Teacher E', percent: '76', mark: 'C' },
        { period: 6, course_name: 'Spanish 2', teacher: 'Teacher F', percent: '68', mark: 'D' },
      ],
      view: {
        classes: [
          {
            period: 1, course_name: 'English 10', teacher: 'Teacher A', percent: '93', mark: 'A',
            urgency: 'strong', delta_7d: 0.0, pct_history: [93.0, 93.0],
            missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
            upcoming: [{ name: 'Essay Draft', description: 'Essay Draft', due_date: '12/19/2026', points_possible: 30 }],
            recent: [{ name: 'Reading Log 5', description: 'Reading Log 5', due_date: '12/09/2026', date_completed: '12/11/2026', points_earned: 19, points_possible: 20, percentage: 95, category: 'Homework', classroom: { topic: 'Persuasive Writing' } }],
            assignments: [
              { name: 'Essay Draft', description: 'Essay Draft', due_date: '12/19/2026', points_possible: 30 },
              { name: 'Reading Log 5', description: 'Reading Log 5', due_date: '12/09/2026', date_completed: '12/11/2026', points_earned: 19, points_possible: 20, percentage: 95, category: 'Homework', classroom: { topic: 'Persuasive Writing' } },
            ],
          },
          {
            period: 2, course_name: 'Biology', teacher: 'Teacher B', percent: '91', mark: 'A-',
            urgency: 'strong', delta_7d: 1.4, pct_history: [89.6, 91.0],
            missing_count: 0, missing: [],
            awaiting_count: 1, awaiting: [{ name: 'Lab 5 Report', description: 'Lab 5 Report', due_date: '12/10/2026', points_possible: 25 }],
            upcoming: [
              { name: 'Lab 6 Write-up', description: 'Lab 6 Write-up', due_date: '12/17/2026', points_possible: 25 },
              { name: 'Cell Quiz', description: 'Cell Quiz', due_date: '12/20/2026', points_possible: 20 },
            ],
            recent: [{ name: 'Lab 4', description: 'Lab 4', due_date: '12/08/2026', date_completed: '12/09/2026', points_earned: 24, points_possible: 25, percentage: 96, category: 'Labs', classroom: { topic: 'Cell Structure' } }],
            assignments: [
              { name: 'Lab 5 Report', description: 'Lab 5 Report', due_date: '12/10/2026', points_possible: 25 },
              { name: 'Lab 6 Write-up', description: 'Lab 6 Write-up', due_date: '12/17/2026', points_possible: 25 },
              { name: 'Cell Quiz', description: 'Cell Quiz', due_date: '12/20/2026', points_possible: 20 },
              { name: 'Lab 4', description: 'Lab 4', due_date: '12/08/2026', date_completed: '12/09/2026', points_earned: 24, points_possible: 25, percentage: 96, category: 'Labs', classroom: { topic: 'Cell Structure' } },
            ],
          },
          {
            period: 3, course_name: 'History', teacher: 'Teacher C', percent: '88', mark: 'B+',
            urgency: 'ok', delta_7d: 0.8, pct_history: [87.2, 88.0],
            missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
            upcoming: [
              { name: 'Document Study', description: 'Document Study', due_date: '12/18/2026', points_possible: 15 },
              { name: 'Chapter 9 Notes', description: 'Chapter 9 Notes', due_date: '12/21/2026', points_possible: 10 },
              { name: 'Timeline Review', description: 'Timeline Review', due_date: '12/22/2026', points_possible: 15 },
            ],
            recent: [{ name: 'DBQ Practice', description: 'DBQ Practice', due_date: '12/07/2026', points_earned: 18, points_possible: 20, percentage: 90, category: 'Essays', classroom: { topic: 'World War II' } }],
            assignments: [
              { name: 'Document Study', description: 'Document Study', due_date: '12/18/2026', points_possible: 15 },
              { name: 'Chapter 9 Notes', description: 'Chapter 9 Notes', due_date: '12/21/2026', points_possible: 10 },
              { name: 'Timeline Review', description: 'Timeline Review', due_date: '12/22/2026', points_possible: 15 },
              { name: 'DBQ Practice', description: 'DBQ Practice', due_date: '12/07/2026', points_earned: 18, points_possible: 20, percentage: 90, category: 'Essays', classroom: { topic: 'World War II' } },
            ],
          },
          {
            period: 4, course_name: 'Physics', teacher: 'Teacher D', percent: '84', mark: 'B',
            urgency: 'watch', delta_7d: -3.0, pct_history: [87.0, 84.0],
            missing_count: 1,
            missing: [{ name: 'Problem Set 4.2', description: 'Problem Set 4.2', due_date: '12/11/2026', aeries_missing: true, points_possible: 15 }],
            awaiting_count: 0, awaiting: [],
            upcoming: [
              { name: 'Unit 4 Quiz', description: 'Unit 4 Quiz', due_date: '12/15/2026', points_possible: 50, category: 'Quizzes', classroom: { topic: 'Unit 4: Forces' } },
              { name: 'Kinematics Lab', description: 'Kinematics Lab', due_date: '12/19/2026', points_possible: 25, category: 'Labs' },
            ],
            recent: [{ name: 'Quiz 3', description: 'Quiz 3', due_date: '12/08/2026', date_completed: '12/10/2026', points_earned: 31, points_possible: 50, percentage: 62, category: 'Quizzes', classroom: { topic: 'Unit 3: Energy' } }],
            assignments: [
              { name: 'Problem Set 4.2', description: 'Problem Set 4.2', due_date: '12/11/2026', aeries_missing: true, points_possible: 15, category: 'Homework' },
              { name: 'Unit 4 Quiz', description: 'Unit 4 Quiz', due_date: '12/15/2026', points_possible: 50, category: 'Quizzes', classroom: { topic: 'Unit 4: Forces' } },
              { name: 'Kinematics Lab', description: 'Kinematics Lab', due_date: '12/19/2026', points_possible: 25, category: 'Labs' },
              { name: 'Quiz 3', description: 'Quiz 3', due_date: '12/08/2026', date_completed: '12/10/2026', points_earned: 31, points_possible: 50, percentage: 62, category: 'Quizzes', classroom: { topic: 'Unit 3: Energy' } },
            ],
          },
          {
            period: 5, course_name: 'Algebra 2', teacher: 'Teacher E', percent: '76', mark: 'C',
            urgency: 'watch', delta_7d: -2.4, pct_history: [78.4, 76.0],
            missing_count: 0, missing: [],
            awaiting_count: 1, awaiting: [{ name: 'Quiz 2', description: 'Quiz 2', due_date: '12/10/2026', points_possible: 25 }],
            upcoming: [{ name: 'Graphing Practice', description: 'Graphing Practice', due_date: '12/18/2026', points_possible: 15 }],
            recent: [{ name: 'Unit 3 Test', description: 'Unit 3 Test', due_date: '12/05/2026', points_earned: 38, points_possible: 50, percentage: 76, category: 'Tests', classroom: { topic: 'Linear Systems' } }],
            assignments: [
              { name: 'Quiz 2', description: 'Quiz 2', due_date: '12/10/2026', points_possible: 25 },
              { name: 'Graphing Practice', description: 'Graphing Practice', due_date: '12/18/2026', points_possible: 15 },
              { name: 'Unit 3 Test', description: 'Unit 3 Test', due_date: '12/05/2026', points_earned: 38, points_possible: 50, percentage: 76, category: 'Tests', classroom: { topic: 'Linear Systems' } },
            ],
          },
          {
            period: 6, course_name: 'Spanish 2', teacher: 'Teacher F', percent: '68', mark: 'D',
            urgency: 'critical', delta_7d: 0.0, pct_history: [68.0, 68.0],
            missing_count: 0, missing: [],
            awaiting_count: 1, awaiting: [{ name: 'Essay', description: 'Essay', due_date: '12/11/2026', points_possible: 30 }],
            upcoming: [
              { name: 'Vocab Quiz 2', description: 'Vocab Quiz 2', due_date: '12/18/2026', points_possible: 20 },
              { name: 'Dialogue Recording', description: 'Dialogue Recording', due_date: '12/20/2026', points_possible: 20 },
            ],
            recent: [{ name: 'Vocab Quiz 1', description: 'Vocab Quiz 1', due_date: '12/06/2026', points_earned: 9, points_possible: 20, percentage: 45, category: 'Quizzes', classroom: { topic: 'La Comida' } }],
            assignments: [
              { name: 'Essay', description: 'Essay', due_date: '12/11/2026', points_possible: 30 },
              { name: 'Vocab Quiz 2', description: 'Vocab Quiz 2', due_date: '12/18/2026', points_possible: 20 },
              { name: 'Dialogue Recording', description: 'Dialogue Recording', due_date: '12/20/2026', points_possible: 20 },
              { name: 'Vocab Quiz 1', description: 'Vocab Quiz 1', due_date: '12/06/2026', points_earned: 9, points_possible: 20, percentage: 45, category: 'Quizzes', classroom: { topic: 'La Comida' } },
            ],
          },
        ],
      },
    },
    {
      sn: '1002',
      name: 'Student 2',
      classes: [
        { period: 1, course_name: 'Art Studio', teacher: 'Teacher G', percent: '96', mark: 'A' },
      ],
      view: {
        classes: [
          {
            period: 1, course_name: 'Art Studio', teacher: 'Teacher G', percent: '96', mark: 'A',
            urgency: 'strong', delta_7d: 1.0, pct_history: [95.0, 96.0],
            missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
            upcoming: [], recent: [], assignments: [],
          },
        ],
      },
    },
  ],
};

const SYNTHETIC_INSIGHTS = {
  students: {
    '1001': {
      as_of: '2026-12-13',
      stories: [
        {
          class: 'Physics',
          tags: ['biggest_risk'],
          story: 'B\n- 6.0 points from an A\n- Pulling it down: Quiz 3 (31/50)\n- Next test (~50 pts): 42+ keeps the B',
        },
        {
          class: 'Biology',
          tags: ['easiest_win'],
          story: 'A\n- 0.6 points from a full A\n- Biggest lift: Lab 5 Report once graded\n- Next quiz (~20 pts): 19+ reaches the A',
        },
        {
          class: 'Spanish 2',
          tags: ['biggest_risk'],
          story: 'D\n- 2.0 points from a C\n- Pulling it down: Vocab Quiz 1 (9/20)\n- Next test (~40 pts): 32+ reaches the C',
        },
      ],
    },
  },
};

const SYNTHETIC_PROGRESS = {
  as_of: '2026-12-13',
  students: [
    {
      sn: '1001',
      name: 'Student 1',
      summary: 'Physics dropped 3.0 points this week; Biology rose 1.4 points.',
      classes: [
        {
          course: 'Physics',
          letter: 'B',
          percent: 84,
          note: 'Down from 91% in October.',
          decline: true,
          was_now: { text: 'Was 87% → now 84%', direction: 'down' },
          series: [
            { date: '2026-09-18', pct: 92 },
            { date: '2026-10-16', pct: 90 },
            { date: '2026-11-13', pct: 87 },
            { date: '2026-12-13', pct: 84 },
          ],
          recent: [
            {
              date: '2026-12-11',
              when: 'Fri, Dec 11',
              from_letter: 'B+',
              from_percent: 87,
              to_letter: 'B',
              to_percent: 84,
              impacts: [
                { title: 'Quiz 3', score: '31/50', direction: 'down', points: '3.0' },
              ],
            },
          ],
          earlier: [
            {
              date: '2026-11-13',
              when: 'Fri, Nov 13',
              from_letter: 'A-',
              from_percent: 90,
              to_letter: 'B+',
              to_percent: 87,
              impacts: [
                { title: 'Unit 2 Exam', score: '38/50', direction: 'down', points: '2.8' },
              ],
            },
          ],
          weak_spots: [
            { name: 'Quizzes', weight: 40, percent: 68, counts: true },
          ],
        },
        {
          course: 'Biology',
          letter: 'A-',
          percent: 91,
          note: 'Steady climb since November.',
          decline: false,
          was_now: { text: 'Was 89.6% → now 91%', direction: 'up' },
          series: [
            { date: '2026-09-18', pct: 88 },
            { date: '2026-10-16', pct: 89 },
            { date: '2026-11-13', pct: 89.6 },
            { date: '2026-12-13', pct: 91 },
          ],
          recent: [],
          earlier: [],
          weak_spots: [],
        },
      ],
    },
  ],
};

async function mountSyntheticRoutes(page) {
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ latest: { ...SYNTHETIC_LATEST, last_scraped: new Date().toISOString() } }),
    })
  );
  await page.route('**/v1/grades/insights', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ insights: SYNTHETIC_INSIGHTS }) })
  );
  await page.route('**/v1/docs/aeries/progress', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: SYNTHETIC_PROGRESS }) })
  );
  await page.route('**/v1/docs/aeries/work', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: { students: [] } }) })
  );
}

async function assertSingleLinePillsAndNoTrailingDot(page) {
  const issues = await page.evaluate(() => {
    const out = [];
    const countLineBoxes = (rects) => {
      const lines = [];
      for (const rr of rects) {
        if (rr.width <= 0 || rr.height <= 0) continue;
        if (!lines.some((y) => Math.abs(y - rr.top) <= 6)) lines.push(rr.top);
      }
      return lines.length;
    };
    const pillSelector = [
      '.weight-pill',
      '.help-miss-pill',
      '.help-delta',
      '.prog-flag-tag',
      '.done-outcome',
      '.done-impact',
      '.done-late',
      '.work-tag',
      '.help-count-chip',
      '.pill-btn',
    ].join(',');
    for (const el of document.querySelectorAll(pillSelector)) {
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) continue;
      const range = document.createRange();
      range.selectNodeContents(el);
      const n = countLineBoxes(Array.from(range.getClientRects()));
      if (n > 1) {
        out.push(`wrapped pill: "${el.textContent.trim()}" (${n} lines)`);
      }
    }
    for (const chip of document.querySelectorAll('.chip')) {
      const r = chip.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) continue;
      const label = chip.querySelector('span') || chip;
      const range = document.createRange();
      if (label === chip) {
        for (const n of chip.childNodes) {
          if (n.nodeType === Node.TEXT_NODE && n.textContent.trim()) {
            range.selectNodeContents(n);
            if (countLineBoxes(Array.from(range.getClientRects())) > 1) {
              out.push(`wrapped chip: "${chip.textContent.trim()}"`);
            }
          }
        }
      } else {
        range.selectNodeContents(label);
        if (countLineBoxes(Array.from(range.getClientRects())) > 1) {
          out.push(`wrapped chip label: "${label.textContent.trim()}"`);
        }
      }
    }
    // Check every visible text node in #appShell: no visual line box may start or end with '·'
    const app = document.getElementById('appShell');
    if (app) {
      const walker = document.createTreeWalker(app, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const text = node.textContent || '';
        if (!text.includes('·')) continue;
        const parent = node.parentElement;
        if (!parent) continue;
        const pr = parent.getBoundingClientRect();
        if (pr.width <= 0 || pr.height <= 0) continue;
        const block = parent.closest('p, li, button, h1, h2, h3, div, .ai-sub, .ai-due-front, .cc-meta, #statusText') || parent;
        const blockTextNodes = [];
        const bw = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
        let bn;
        while ((bn = bw.nextNode())) {
          if (bn.parentElement && bn.parentElement.getBoundingClientRect().width > 0) {
            blockTextNodes.push(bn);
          }
        }
        const myIdx = blockTextNodes.indexOf(node);
        for (let i = 0; i < text.length; i++) {
          if (text[i] !== '·') continue;
          const dotRange = document.createRange();
          dotRange.setStart(node, i);
          dotRange.setEnd(node, i + 1);
          const dotRect = dotRange.getBoundingClientRect();
          if (!dotRect || dotRect.width <= 0) continue;
          // Check next non-whitespace char: if on a lower line, this line ends with '·'
          let nextRect = null;
          let foundNext = false;
          for (let ni = myIdx; ni < blockTextNodes.length && !foundNext; ni++) {
            const tn = blockTextNodes[ni];
            const t = tn.textContent || '';
            const startPos = ni === myIdx ? i + 1 : 0;
            for (let j = startPos; j < t.length; j++) {
              if (!/\s/.test(t[j])) {
                const nr = document.createRange();
                nr.setStart(tn, j);
                nr.setEnd(tn, j + 1);
                nextRect = nr.getBoundingClientRect();
                foundNext = true;
                break;
              }
            }
          }
          if (nextRect && nextRect.width > 0 && nextRect.top > dotRect.bottom - 2) {
            out.push(`line ends with middot in "${block.textContent.replace(/\s+/g, ' ').trim()}"`);
          }
          // Check previous non-whitespace char: if on an upper line (or none), this line starts with '·'
          let prevRect = null;
          let foundPrev = false;
          for (let pi = myIdx; pi >= 0 && !foundPrev; pi--) {
            const tn = blockTextNodes[pi];
            const t = tn.textContent || '';
            const endPos = pi === myIdx ? i - 1 : t.length - 1;
            for (let j = endPos; j >= 0; j--) {
              if (!/\s/.test(t[j])) {
                const pr2 = document.createRange();
                pr2.setStart(tn, j);
                pr2.setEnd(tn, j + 1);
                prevRect = pr2.getBoundingClientRect();
                foundPrev = true;
                break;
              }
            }
          }
          if (!foundPrev || (prevRect && prevRect.width > 0 && dotRect.top > prevRect.bottom - 2)) {
            out.push(`line starts with middot in "${block.textContent.replace(/\s+/g, ' ').trim()}"`);
          }
        }
      }
      // Check every visible .meta-line:
      // 1) First segment on every visual line has its ::before middot clipped outside .meta-line's left edge
      // 2) .meta-line must NOT wrap when the combined natural width of its segments fits inside .meta-line
      for (const ml of app.querySelectorAll('.meta-line')) {
        const mlRect = ml.getBoundingClientRect();
        if (mlRect.width <= 0 || mlRect.height <= 0) continue;
        const segs = Array.from(ml.querySelectorAll(':scope > .meta-line-inner > .meta-seg'))
          .filter((s) => {
            const r = s.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && getComputedStyle(s).display !== 'none';
          });
        if (!segs.length) continue;
        const sepW = parseFloat(getComputedStyle(segs[0], '::before').width) || 0;
        const lines = [];
        for (const seg of segs) {
          const sr = seg.getBoundingClientRect();
          let line = lines.find((l) => Math.abs(l.top - sr.top) < 6);
          if (!line) {
            line = { top: sr.top, segs: [] };
            lines.push(line);
          }
          line.segs.push({ seg, rect: sr });
        }
        // Check first segment on each visual line has its ::before middot clipped
        for (const line of lines) {
          line.segs.sort((a, b) => a.rect.left - b.rect.left);
          const first = line.segs[0];
          if (sepW > 0 && first.rect.left + sepW > mlRect.left + 1.5) {
            out.push(`visible leading middot in meta-line "${ml.textContent.trim()}" (firstSegLeft=${Math.round(first.rect.left)}, sepW=${Math.round(sepW)}, containerLeft=${Math.round(mlRect.left)})`);
          }
        }
        // Check unnecessary wrapping: if >1 line, combined natural width must exceed container width
        if (lines.length > 1) {
          const naturalWidth = segs.reduce((sum, s) => sum + s.getBoundingClientRect().width, 0) - sepW;
          if (naturalWidth <= mlRect.width - 1) {
            out.push(`meta-line wrapped unnecessarily: natural=${Math.round(naturalWidth)}px <= container=${Math.round(mlRect.width)}px in "${ml.textContent.trim()}"`);
          }
        }
      }
      // Check every visible .meta-seg and .nowrap segment fits within its container
      for (const seg of app.querySelectorAll('.meta-seg, .nowrap')) {
        const sr = seg.getBoundingClientRect();
        if (sr.width <= 0 || sr.height <= 0) continue;
        const container = seg.closest('.meta-line, p, li, button, section, header, .card, .ai-sub-row, .ai-sub, .ai-due-front, .cc-meta, #statusLine') || seg.parentElement;
        if (!container) continue;
        const cr = container.getBoundingClientRect();
        if (cr.width > 0 && sr.right > cr.right + 1.5) {
          out.push(`nowrap segment overflows container: "${seg.textContent.trim()}" (${Math.round(sr.right - cr.right)}px)`);
        }
      }
    }
    return out;
  });
  expect(issues).toEqual([]);
}

async function assertMinFontSize(page, minPx) {
  const offenders = await page.evaluate((min) => {
    const out = [];
    const root = document.getElementById('appShell');
    if (!root) return out;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const seen = new Set();
    let node;
    while ((node = walker.nextNode())) {
      if (!node.nodeValue || !node.nodeValue.trim()) continue;
      const el = node.parentElement;
      if (!el || seen.has(el)) continue;
      seen.add(el);
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      const style = getComputedStyle(el);
      if (style.visibility === 'hidden' || style.display === 'none') continue;
      const fs = parseFloat(style.fontSize);
      if (fs < min - 0.01) {
        out.push({ tag: el.tagName, cls: el.className, text: node.nodeValue.trim().slice(0, 40), fs });
      }
    }
    return out;
  }, minPx);
  expect(offenders, `Elements with font-size < ${minPx}px`).toEqual([]);
}

const VIEWPORTS = [
  { name: 'phone-390x844', width: 390, height: 844, expectedFont: 16, expectedBody: 15, minTap: 44, desktop: false, hasTouch: true },
  { name: 'laptop-1440x900', width: 1440, height: 900, expectedFont: 16, desktop: true, hasTouch: false },
  { name: 'car-1920x1200', width: 1920, height: 1200, expectedFont: 22, desktop: true, hasTouch: true },
];

for (const vp of VIEWPORTS) {
  test.describe(`viewport ${vp.name}`, () => {
    test.use({ hasTouch: vp.hasTouch });
    test(`Clean Modern 4-tab shell at ${vp.name}`, async ({ page }) => {
    const errors = [];
    page.on('pageerror', (err) => errors.push(String(err)));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    await page.setViewportSize({ width: vp.width, height: vp.height });
    await mountSyntheticRoutes(page);

    // Dec 22 is outside the 7-day window, so Timeline Review stays "Due Tue, Dec 22".
    await page.clock.install({ time: new Date('2026-12-14T17:00:00Z') });
    await page.goto('/');
    await page.locator('#pinInput').fill(FIXTURE_PIN);
    await page.locator('#unlockBtn').click();

    await expect(page.getByRole('heading', { name: 'Current standing' })).toBeVisible();
    await expect(page.locator('.class-card')).toHaveCount(6);

    // Verify responsive base font size & tap targets >= 48px
    const metrics = await page.evaluate(() => {
      const htmlFs = parseFloat(getComputedStyle(document.documentElement).fontSize);
      const bodyFs = parseFloat(getComputedStyle(document.body).fontSize);
      const tabs = document.getElementById('tabNav').getBoundingClientRect();
      const side = document.querySelector('.attn').getBoundingClientRect();
      const buttons = [...document.querySelectorAll('#kidSwitch button, #tabNav .tab, #settingsBtn, #appShell .btn')];
      const minTap = Math.min(...buttons.map((b) => Math.min(b.getBoundingClientRect().width, b.getBoundingClientRect().height)));
      return { htmlFs, bodyFs, tabs, side, minTap };
    });

    expect(metrics.htmlFs).toBe(vp.expectedFont);
    expect(metrics.bodyFs).toBe(vp.expectedBody ?? vp.expectedFont);
    expect(metrics.minTap).toBeGreaterThanOrEqual(vp.minTap ?? 48);

    if (vp.desktop) {
      // Left rail on left edge; Needs attention in right side column
      expect(metrics.tabs.left).toBeLessThanOrEqual(1);
      expect(metrics.tabs.width).toBeLessThan(360);
      expect(metrics.side.left).toBeGreaterThan(vp.width * 0.55);
    } else {
      // Bottom tab bar at bottom of phone viewport
      expect(metrics.tabs.bottom).toBeGreaterThanOrEqual(vp.height - 2);
      expect(metrics.tabs.width).toBeGreaterThanOrEqual(vp.width - 2);
    }

    // Verify Home features: compact school-year progress bar with quarter, since_yesterday, 7-day arrows, was/now line with real →, Grade notes with badges
    await expect(page.locator('.year-progress-compact')).toBeVisible();
    await expect(page.locator('.year-progress-compact .meta-seg').first()).toHaveText(/Q\d/);
    await expect(page.locator('.year-progress-compact')).toContainText(/days left/);
    await expect(page.locator('.since-yesterday')).toContainText('Physics dropped 3.0 points after Quiz 3.');
    await expect(page.locator('.class-card .trend').first()).toBeVisible();
    await expect(page.locator('.cc-was', { hasText: 'Was 87% → now 84%' })).toBeVisible();
    await expect(page.locator('.note .badge.risk', { hasText: 'Biggest risk' })).toBeVisible();
    await expect(page.locator('.note .badge.win', { hasText: 'Easiest win' })).toBeVisible();

    // Settings drawer reachable from header button on Home
    await page.locator('#settingsBtn').click();
    await expect(page.locator('#settingsOverlay')).toBeVisible();
    await expect(page.locator('#settingsLockBtn')).toBeVisible();
    await page.locator('#settingsClose').click();
    await expect(page.locator('#settingsOverlay')).toBeHidden();

    if (!vp.desktop) {
      await assertMinFontSize(page, 15);
      // Verify nothing in the first phone Home screen's Needs attention card sits under #tabNav
      const overlap = await page.evaluate(() => {
        const navTop = document.getElementById('tabNav').getBoundingClientRect().top;
        const btn = document.querySelector('.attn .btn-primary');
        const btnBottom = btn ? btn.getBoundingClientRect().bottom : 0;
        const items = [...document.querySelectorAll('.attn .attn-item')];
        const cutItem = items.find((el) => el.getBoundingClientRect().bottom > navTop + 1);
        return { navTop, btnBottom, hasCutItem: !!cutItem };
      });
      expect(overlap.hasCutItem, 'An item in Needs attention is cut off by #tabNav').toBe(false);
      expect(overlap.btnBottom, "'See everything upcoming' should sit above #tabNav").toBeLessThanOrEqual(overlap.navTop + 1);
    }

    const homeDue7Count = Number(await page.locator('.chip.c-due b').textContent());
    const homeAttnTitles = await page.locator('.attn .attn-item .ai-title').allTextContents();
    expect(homeAttnTitles.slice(0, 2)).toEqual(['Problem Set 4.2', 'Unit 4 Quiz']);

    if (process.env.CAPTURE_ARTIFACTS === '1') {
      fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
      await page.screenshot({ path: path.join(ARTIFACT_DIR, `slice4-home-${vp.name}.png`), fullPage: false });
    }

    // Class sheet -> Grade history on subrow, tapping assignment opens Assignment sheet with back button
    await page.locator('.class-card', { hasText: 'Physics' }).click();
    await expect(page.locator('#glanceDrawer')).toHaveClass(/open/);
    await expect(page.locator('.glance-drawer-subrow #glanceHistory')).toBeVisible();
    if (process.env.CAPTURE_ARTIFACTS === '1' && vp.name === 'phone-390x844') {
      await page.waitForTimeout(320);
      await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice4-class-sheet-phone-390x844.png'), fullPage: false });
    }
    await page.locator('#glanceWorkList .glance-work-btn', { hasText: 'Quiz 3' }).click();
    await expect(page.locator('#workSheet')).toHaveClass(/open/);
    await expect(page.locator('#workSheetBack')).toContainText('Physics');
    await expect(page.locator('#workSheetBody')).toContainText('down 3.0 pts');
    await expect(page.locator('#workSheetBody')).toContainText('Quizzes · 40% of grade');
    await expect(page.locator('#workSheetBody')).toContainText('Unit 3: Energy');
    if (process.env.CAPTURE_ARTIFACTS === '1' && vp.name === 'phone-390x844') {
      await page.waitForTimeout(320);
      await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice4-assignment-sheet-phone-390x844.png'), fullPage: false });
    }
    await page.locator('#workSheetClose').click();
    await expect(page.locator('#workSheet')).not.toHaveClass(/open/);

    // Test Upcoming tab: shared 7-day window, due dates up front, small weight pills, badge === 'All'
    const badgeCount = Number(await page.locator('#upcomingBadge').textContent());
    await page.locator('#tabNav [data-tab="upcoming"]').click();
    await expect(page.getByRole('heading', { name: 'Upcoming' })).toBeVisible();
    await expect(page.getByText('Everything due this year')).toBeVisible();
    await expect(page.locator('.ai-due-front').first()).toBeVisible();
    await expect(page.locator('.weight-pill').first()).toBeVisible();
    await expect(page.locator('.pill-btn[data-up-filter="all"]')).toHaveText(`All (${badgeCount})`);
    await expect(page.locator('.pill-btn[data-up-filter="due"]')).toHaveText(`Due in 7 days (${homeDue7Count})`);
    await expect(page.locator('#mainContent .attn-item')).toHaveCount(badgeCount);
    const upcomingTitles = () => page.locator('#mainContent .attn-item .ai-title').allTextContents();
    await expect(await upcomingTitles()).toEqual([
      'Timeline Review',
      'Chapter 9 Notes',
      'Cell Quiz',
      'Dialogue Recording',
      'Essay Draft',
      'Kinematics Lab',
      'Document Study',
      'Graphing Practice',
      'Vocab Quiz 2',
      'Lab 6 Write-up',
      'Unit 4 Quiz',
      'Essay',
      'Problem Set 4.2',
      'Lab 5 Report',
      'Quiz 2',
    ]);
    await page.locator('.pill-btn[data-up-filter="due"]').click();
    await expect(await upcomingTitles()).toEqual([
      'Chapter 9 Notes',
      'Cell Quiz',
      'Dialogue Recording',
      'Essay Draft',
      'Kinematics Lab',
      'Document Study',
      'Graphing Practice',
      'Vocab Quiz 2',
      'Lab 6 Write-up',
      'Unit 4 Quiz',
    ]);
    await page.locator('.pill-btn[data-up-filter="missing"]').click();
    await expect(await upcomingTitles()).toEqual(['Problem Set 4.2']);
    await page.locator('.pill-btn[data-up-filter="waiting"]').click();
    await expect(await upcomingTitles()).toEqual(['Essay', 'Lab 5 Report', 'Quiz 2']);
    await page.locator('.pill-btn[data-up-filter="all"]').click();
    await expect(
      page.locator('#mainContent .attn-item', { hasText: 'Timeline Review' }).locator('.ai-due-front'),
    ).toContainText('Due Tue, Dec 22');
    if (!vp.desktop) {
      await assertMinFontSize(page, 15);
      await assertSingleLinePillsAndNoTrailingDot(page);
    }
    if (process.env.CAPTURE_ARTIFACTS === '1' && vp.name === 'phone-390x844') {
      await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice4-upcoming-phone-390x844.png'), fullPage: false });
    }
    // Tap an Upcoming assignment -> opens Assignment sheet
    await page.locator('#mainContent .attn-item', { hasText: 'Unit 4 Quiz' }).click();
    await expect(page.locator('#workSheet')).toHaveClass(/open/);
    await expect(page.locator('#workSheetTitle')).toHaveText('Unit 4 Quiz');
    await expect(page.locator('#workSheetBody')).toContainText('Unit 4: Forces');
    await page.locator('#workSheetClose').click();

    // Test Done tab: newest first, shows score/outcome/topic, class filters, tap row -> Assignment sheet
    await page.locator('#tabNav [data-tab="done"]').click();
    await expect(page.getByRole('heading', { name: 'Done' })).toBeVisible();
    await expect(page.locator('.filter-row.scroll-row')).toBeVisible();
    const doneTitles = await page.locator('#mainContent .done-row .ai-title').allTextContents();
    expect(doneTitles).toEqual([
      'Reading Log 5',
      'Quiz 3',
      'Lab 4',
      'DBQ Practice',
      'Vocab Quiz 1',
      'Unit 3 Test',
    ]);
    await expect(page.locator('#mainContent .done-row', { hasText: 'Reading Log 5' }).locator('.done-topic')).toHaveText('Persuasive Writing');
    await expect(page.locator('#mainContent .done-row', { hasText: 'Reading Log 5' }).locator('.done-outcome')).toHaveText('95% · A');
    await expect(page.locator('#mainContent .done-row', { hasText: 'Quiz 3' }).locator('.done-impact')).toContainText('↓ 3.0 pts');
    await expect(page.locator('#mainContent .done-row', { hasText: 'Quiz 3' }).locator('.done-topic')).toHaveText('Unit 3: Energy');
    if (!vp.desktop) {
      await assertMinFontSize(page, 15);
      await assertSingleLinePillsAndNoTrailingDot(page);
    }
    if (process.env.CAPTURE_ARTIFACTS === '1') {
      fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
      await page.waitForTimeout(320);
      await page.screenshot({ path: path.join(ARTIFACT_DIR, `slice5-done-${vp.name}.png`), fullPage: false });
    }
    // Filter by Physics, then back to All classes
    await page.locator('.pill-btn[data-done-filter="Physics"]').click();
    await expect(page.locator('#mainContent .done-row')).toHaveCount(1);
    await page.locator('.pill-btn[data-done-filter="all"]').click();
    await expect(page.locator('#mainContent .done-row')).toHaveCount(6);
    // Tap Quiz 3 -> Assignment sheet with grade impact
    await page.locator('#mainContent .done-row', { hasText: 'Quiz 3' }).click();
    await expect(page.locator('#workSheet')).toHaveClass(/open/);
    await expect(page.locator('#workSheetBody')).toContainText('Moved grade');
    await expect(page.locator('#workSheetBody')).toContainText('down 3.0 pts');
    if (process.env.CAPTURE_ARTIFACTS === '1' && vp.name === 'phone-390x844') {
      await page.waitForTimeout(320);
      await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice5-assignment-sheet-phone-390x844.png'), fullPage: false });
    }
    await page.locator('#workSheetClose').click();

    // Test Help tab -> Slice 6 needs-help overview + ALL inline Progress features + scroll reset on class drill-in
    await page.locator('#tabNav [data-tab="help"]').click();
    await expect(page.getByRole('heading', { name: 'Help & Progress' })).toBeVisible();
    await expect(page.getByText('Through Sun, Dec 13')).toBeVisible();
    await expect(page.locator('.since-yesterday')).toContainText('Physics dropped 3.0 points after Quiz 3.');
    // Summary counts match rendered Weakest classes, Missing, and Low-scored lists
    await expect(page.locator('[data-help-stat="classes"] b')).toHaveText('3');
    await expect(page.locator('[data-help-stat="missing"] b')).toHaveText('1');
    await expect(page.locator('[data-help-stat="low"] b')).toHaveText('2');
    await expect(page.locator('#helpWeakClassesList > li')).toHaveCount(3);
    await expect(page.locator('#helpWeakTopicsList > li')).toHaveCount(3);
    await expect(page.locator('#helpWorkList > li')).toHaveCount(3);
    await expect(page.locator('#helpWorkCount')).toHaveText('3 items');
    await expect(page.locator('#helpWeakTopicsList')).toContainText('La Comida');
    await expect(page.locator('#helpWeakTopicsList')).toContainText('Unit 3: Energy');
    await expect(page.locator('#helpWeakTopicsList')).toContainText('Linear Systems');
    // No stray dot separators that can strand at line ends when wrapping
    await expect(page.locator('.meta-sep')).toHaveCount(0);
    // At 390px phone, 'Missing & low-scored' heading stays on one line beside the count chip,
    // and the fresh status line stays on one line.
    if (vp.name === 'phone-390x844') {
      const headingLayout = await page.evaluate(() => {
        const h2 = document.querySelector('#helpNeedsSection .help-work-head h2');
        const chip = document.getElementById('helpWorkCount');
        const statusText = document.getElementById('statusText');
        const hr = h2.getBoundingClientRect();
        const cr = chip.getBoundingClientRect();
        return {
          h2Height: hr.height,
          sameRow: Math.abs(hr.top - cr.top) < 12,
          statusHeight: statusText.getBoundingClientRect().height,
        };
      });
      expect(headingLayout.h2Height).toBeLessThan(36);
      expect(headingLayout.sameRow).toBe(true);
      expect(headingLayout.statusHeight).toBeLessThanOrEqual(30);
    }
    // Existing Progress features intact
    await expect(page.locator('#inlineProgress svg.spark circle').first()).toBeVisible();
    await expect(page.locator('#inlineProgress .prog-trend .prog-axis').first()).toBeVisible();
    await expect(page.locator('#inlineProgress .prog-flag-tag', { hasText: 'Multi-week decline' })).toBeVisible();
    await expect(page.locator('#inlineProgress .prog-hit', { hasText: 'Quiz 3' })).toBeVisible();
    await expect(page.locator('#inlineProgress .prog-hit', { hasText: 'down 3.0 pts' })).toBeVisible();
    await expect(page.locator('#inlineProgress .prog-was', { hasText: 'Was 87% → now 84%' })).toBeVisible();
    await expect(page.getByText('Earlier moves')).toBeVisible();
    await expect(page.locator('.year-bar-track')).toBeVisible();
    if (!vp.desktop) {
      await assertMinFontSize(page, 15);
      await assertSingleLinePillsAndNoTrailingDot(page);
    }
    if (process.env.CAPTURE_ARTIFACTS === '1') {
      fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
      await page.waitForTimeout(320);
      await page.screenshot({ path: path.join(ARTIFACT_DIR, `slice6-help-${vp.name}.png`), fullPage: false });
    }
    // Tapping a missing/low-scored work item opens Assignment sheet
    await page.locator('#helpWorkList .help-work-row', { hasText: 'Vocab Quiz 1' }).click();
    await expect(page.locator('#workSheet')).toHaveClass(/open/);
    await expect(page.locator('#workSheetTitle')).toHaveText('Vocab Quiz 1');
    await page.locator('#workSheetClose').click();

    await page.locator('#settingsBtn').click();
    await expect(page.locator('#settingsOverlay')).toBeVisible();
    await page.locator('#settingsClose').click();

    // Scroll down then drill into Physics class progress view -> scroll resets to top
    await page.evaluate(() => { document.getElementById('scrollArea').scrollTop = 260; });
    await page.locator('#inlineProgress [data-prog-course="Physics"]').click();
    await expect(page.getByText('Move timeline')).toBeVisible();
    const scrollAfterDrill = await page.evaluate(() => document.getElementById('scrollArea').scrollTop);
    expect(scrollAfterDrill).toBe(0);
    await expect(page.locator('#inlineProgress svg.spark circle').first()).toBeVisible();

    expect(errors).toEqual([]);
  });
  });
}

test('stale/very-stale status warnings, since_yesterday, and summer-break empty term card', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  // Freeze clock at Dec 14, 2026 9:00 AM PST (17:00Z) so 1-missed and 2-missed schedule states are deterministic
  await page.clock.install({ time: new Date('2026-12-14T17:00:00Z') });
  const staleDate = '2026-12-13T09:25:00Z'; // 1 missed scrape (Dec 14 1:22 AM PST missed)
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          ...SYNTHETIC_LATEST,
          last_updated: staleDate,
          students: [
            { ...SYNTHETIC_LATEST.students[0], since_yesterday: 'Physics dropped 3.0 points after Quiz 3.' },
          ],
        },
      }),
    })
  );
  await page.route('**/v1/grades/insights', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ insights: { students: {} } }) })
  );
  await page.route('**/v1/docs/aeries/progress', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: { students: [] } }) })
  );
  await page.route('**/v1/docs/aeries/work', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: { students: [] } }) })
  );

  await page.goto('/');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();

  const assertStatusSingleLine = async (label) => {
    const h = await page.evaluate(() => document.getElementById('statusText').getBoundingClientRect().height);
    expect(h, `statusText should be 1 line on 390px phone in ${label} state`).toBeLessThanOrEqual(30);
  };

  const visibleStatusSegments = async () =>
    page.evaluate(() =>
      Array.from(document.querySelectorAll('#statusText .meta-seg'))
        .filter((el) => getComputedStyle(el).display !== 'none')
        .map((el) => el.innerText.trim())
    );

  // Amber stale (1 missed scheduled scrape) — visible on every tab, 1 line on 390px phone
  await expect(page.locator('#statusLine')).toHaveClass(/\bstale\b/);
  await expect(page.locator('#statusLine')).not.toHaveClass(/very-stale/);
  await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'stale');
  expect(await visibleStatusSegments()).toEqual(['Missed last night', 'updated Dec 13']);
  await expect(page.locator('#statusLine')).toHaveAttribute('title', /Overnight check missed.*1:25 AM PT/);
  await assertStatusSingleLine('stale');
  for (const tab of ['upcoming', 'done', 'help', 'home']) {
    await page.locator(`#tabNav [data-tab="${tab}"]`).click();
    await expect(page.locator('#statusLine')).toBeVisible();
    await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'stale');
    await assertSingleLinePillsAndNoTrailingDot(page);
  }

  // Red very-stale (2 missed scheduled scrapes: Dec 13 & Dec 14 missed)
  const veryStaleDate = '2026-12-12T09:25:00Z';
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          ...SYNTHETIC_LATEST,
          last_updated: veryStaleDate,
          students: [
            { ...SYNTHETIC_LATEST.students[0], since_yesterday: 'Physics dropped 3.0 points after Quiz 3.' },
          ],
        },
      }),
    })
  );
  await page.reload();

  await expect(page.locator('#statusLine')).toHaveClass(/very-stale/);
  expect(await visibleStatusSegments()).toEqual(['Not updated since Dec 12']);
  await expect(page.locator('#statusLine')).toHaveAttribute('title', /Not updated since Dec 12, 1:25 AM PT/);
  await assertStatusSingleLine('very-stale');
  for (const tab of ['home', 'upcoming', 'done', 'help']) {
    await page.locator(`#tabNav [data-tab="${tab}"]`).click();
    await assertSingleLinePillsAndNoTrailingDot(page);
  }
  await page.locator('#tabNav [data-tab="home"]').click();
  await expect(page.locator('.since-yesterday')).toContainText('Physics dropped 3.0 points after Quiz 3.');
  await assertMinFontSize(page, 17);

  if (process.env.CAPTURE_ARTIFACTS === '1') {
    fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
    await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice3-stale-header-phone-390x844.png'), fullPage: false });
  }

  // Summer break with no classes replaces Needs attention with "School year ended" card
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          last_updated: new Date().toISOString(),
          summer_break: true,
          school_session: { term_label: 'Summer', last_day: '2026-06-05', next_first_day: '2026-08-18' },
          students: [{ sn: '1001', name: 'Student 1', classes: [], view: { classes: [] } }],
        },
      }),
    })
  );
  await page.reload();
  await expect(page.getByRole('heading', { name: 'School year ended' })).toBeVisible();
  await expect(page.getByText(/Grades resume after first day/)).toBeVisible();
  await expect(page.locator('.attn')).toHaveCount(0);
  await expect(page.locator('#statusLine')).toHaveClass(/\bpaused\b/);
  await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'summer');
  expect(await visibleStatusSegments()).toEqual(['Summer break', 'back Aug 18']);
  await expect(page.locator('#statusText')).not.toContainText('Summer break · Summer');
  await assertStatusSingleLine('summer');
  await assertMinFontSize(page, 17);

  if (process.env.CAPTURE_ARTIFACTS === '1') {
    await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice3-summer-phone-390x844.png'), fullPage: false });
  }

  // No-school break (school_session.active === false, summer_break === false) shows honest paused state
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          ...SYNTHETIC_LATEST,
          last_updated: veryStaleDate,
          summer_break: false,
          school_session: { active: false, reason: 'Winter recess', next_first_day: '2027-01-05' },
        },
      }),
    })
  );
  await page.reload();
  await expect(page.locator('#statusLine')).toHaveClass(/\bpaused\b/);
  await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'no-school');
  expect(await visibleStatusSegments()).toEqual(['No school', 'back Jan 5']);
  await assertStatusSingleLine('no-school');
  await expect(page.locator('#statusLine')).not.toHaveClass(/stale/);
  // Per-student freshness: Kid A (Student 1) succeeded today, Kid B (Student 2) failed yesterday
  await page.route('**/v1/grades/latest', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          ...SYNTHETIC_LATEST,
          last_updated: '2026-12-14T09:08:00Z',
          students: [
            { ...SYNTHETIC_LATEST.students[0], last_scraped: '2026-12-14T09:08:00Z' },
            { ...SYNTHETIC_LATEST.students[1], last_scraped: '2026-12-13T09:24:00Z' },
          ],
        },
      }),
    })
  );
  await page.reload();
  await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'fresh');
  await expect(page.locator('#statusText')).toContainText('Aeries updated today');
  await assertStatusSingleLine('per-student-fresh');
  await page.locator('#kidSwitch button', { hasText: 'Student 2' }).click();
  await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', 'stale');
  expect(await visibleStatusSegments()).toEqual(['Missed last night', 'updated Dec 13']);
  await assertStatusSingleLine('per-student-stale');
});

test('320px narrow phone fits Home, Upcoming, Done, and Help with zero overflow, single-line pills, and stale/very-stale <= 2 rows', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.clock.install({ time: new Date('2026-12-14T17:00:00Z') });
  await mountSyntheticRoutes(page);
  await page.goto('/');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();

  for (const tab of ['home', 'upcoming', 'done', 'help']) {
    await page.locator(`#tabNav [data-tab="${tab}"]`).click();
    await expect(page.locator('#statusLine')).toBeVisible();
    const overflow = await page.evaluate(() => {
      const sa = document.getElementById('scrollArea');
      return {
        docOverflow: document.documentElement.scrollWidth - window.innerWidth,
        scrollOverflow: sa ? sa.scrollWidth - sa.clientWidth : 0,
        statusHeight: document.getElementById('statusText').getBoundingClientRect().height,
      };
    });
    expect(overflow.docOverflow, `doc horizontal overflow on ${tab} at 320px`).toBeLessThanOrEqual(1);
    expect(overflow.scrollOverflow, `scrollArea horizontal overflow on ${tab} at 320px`).toBeLessThanOrEqual(1);
    expect(overflow.statusHeight, `statusText <= 2 rows on ${tab} at 320px`).toBeLessThanOrEqual(58);
    await assertMinFontSize(page, 17);
    await assertSingleLinePillsAndNoTrailingDot(page);
    const clippedChips = await page.evaluate(() => {
      const bad = [];
      for (const el of document.querySelectorAll('.chip')) {
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        if (el.scrollWidth > el.clientWidth + 1 || r.right > window.innerWidth + 1) {
          bad.push(el.textContent.trim());
        }
      }
      return bad;
    });
    expect(clippedChips).toEqual([]);
  }

  // Also verify stale and very-stale headers at 320px across every tab stay <= 2 rows with zero overflow or trailing middots
  for (const [label, stamp, expectedState] of [
    ['stale', '2026-12-13T09:25:00Z', 'stale'],
    ['very-stale', '2026-12-12T09:25:00Z', 'very-stale'],
  ]) {
    await page.route('**/v1/grades/latest', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ latest: { ...SYNTHETIC_LATEST, last_updated: stamp } }),
      })
    );
    await page.reload();
    await expect(page.locator('#statusLine')).toHaveAttribute('data-freshness', expectedState);
    for (const tab of ['home', 'upcoming', 'done', 'help']) {
      await page.locator(`#tabNav [data-tab="${tab}"]`).click();
      const metrics = await page.evaluate(() => ({
        docOverflow: document.documentElement.scrollWidth - window.innerWidth,
        statusHeight: document.getElementById('statusText').getBoundingClientRect().height,
      }));
      expect(metrics.docOverflow, `320px overflow on ${tab} in ${label}`).toBeLessThanOrEqual(1);
      expect(metrics.statusHeight, `320px statusText <= 2 rows on ${tab} in ${label}`).toBeLessThanOrEqual(58);
      await assertSingleLinePillsAndNoTrailingDot(page);
    }
  }

  if (process.env.CAPTURE_ARTIFACTS === '1') {
    fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
    await page.locator('#tabNav [data-tab="home"]').click();
    await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice7-home-320x568.png'), fullPage: false });
    await page.locator('#tabNav [data-tab="help"]').click();
    await page.screenshot({ path: path.join(ARTIFACT_DIR, 'slice7-help-320x568.png'), fullPage: false });
  }
});

test('Done feed reads history.completed and history.scored_on from live work doc', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mountSyntheticRoutes(page);

  const syntheticWorkDoc = {
    students: [
      {
        sn: '1001',
        name: 'Student 1',
        items: [
          {
            id: 'wk-1',
            class_name: 'History',
            title: 'Earlier Due Finished Latest',
            bucket: 'done',
            due_date: '2026-12-03',
            due_iso: '2026-12-03',
            points_earned: 19,
            points_possible: 20,
            percentage: 95,
            category: 'Essays',
            topic: 'Industrial Era',
            history: { completed: '2026-12-12' },
          },
          {
            id: 'wk-2',
            class_name: 'Physics',
            title: 'Scored Only Item',
            bucket: 'done',
            due_date: '2026-12-05',
            due_iso: '2026-12-05',
            points_earned: 42,
            points_possible: 50,
            percentage: 84,
            category: 'Quizzes',
            topic: 'Unit 3: Energy',
            history: { scored_on: '2026-12-11' },
          },
          {
            id: 'wk-3',
            class_name: 'Biology',
            title: 'Later Due Finished Earlier',
            bucket: 'done',
            due_date: '2026-12-10',
            due_iso: '2026-12-10',
            points_earned: 24,
            points_possible: 25,
            percentage: 96,
            category: 'Labs',
            topic: 'Cell Structure',
            history: { completed: '2026-12-09' },
          },
        ],
      },
    ],
  };

  await page.route('**/v1/docs/aeries/work', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: syntheticWorkDoc }) })
  );

  await page.goto('/');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();
  await page.locator('#tabNav [data-tab="done"]').click();
  await expect(page.getByRole('heading', { name: 'Done' })).toBeVisible();

  const titles = await page.locator('#mainContent .done-row .ai-title').allTextContents();
  expect(titles).toEqual([
    'Earlier Due Finished Latest',
    'Scored Only Item',
    'Later Due Finished Earlier',
  ]);

  await expect(
    page.locator('#mainContent .done-row', { hasText: 'Earlier Due Finished Latest' }).locator('.done-lead'),
  ).toContainText('Graded Sat, Dec 12');
  await expect(
    page.locator('#mainContent .done-row', { hasText: 'Scored Only Item' }).locator('.done-lead'),
  ).toContainText('Graded Fri, Dec 11');
  await expect(
    page.locator('#mainContent .done-row', { hasText: 'Later Due Finished Earlier' }).locator('.done-lead'),
  ).toContainText('Graded Wed, Dec 9');
});

test('Help tab works on direct ?tab=help load, student switch, and refresh without Home rendering', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mountSyntheticRoutes(page);

  let refreshCount = 0;
  const student2Initial = {
    sn: '1002',
    name: 'Student 2',
    classes: [
      { period: 1, course_name: 'Geometry', teacher: 'Teacher G', percent: '71', mark: 'C-' },
      { period: 2, course_name: 'Art Studio', teacher: 'Teacher H', percent: '96', mark: 'A' },
    ],
    view: {
      classes: [
        {
          period: 1, course_name: 'Geometry', teacher: 'Teacher G', percent: '71', mark: 'C-',
          urgency: 'watch', delta_7d: -2.5, pct_history: [73.5, 71.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
        {
          period: 2, course_name: 'Art Studio', teacher: 'Teacher H', percent: '96', mark: 'A',
          urgency: 'strong', delta_7d: 1.0, pct_history: [95.0, 96.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
      ],
    },
  };
  const student2Refreshed = {
    sn: '1002',
    name: 'Student 2',
    classes: [
      { period: 1, course_name: 'Geometry', teacher: 'Teacher G', percent: '88', mark: 'B+' },
      { period: 2, course_name: 'World History', teacher: 'Teacher H', percent: '69', mark: 'D+' },
    ],
    view: {
      classes: [
        {
          period: 1, course_name: 'Geometry', teacher: 'Teacher G', percent: '88', mark: 'B+',
          urgency: 'ok', delta_7d: 1.0, pct_history: [87.0, 88.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
        {
          period: 2, course_name: 'World History', teacher: 'Teacher H', percent: '69', mark: 'D+',
          urgency: 'critical', delta_7d: -4.0, pct_history: [73.0, 69.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
      ],
    },
  };

  await page.route('**/v1/grades/latest', (route) => {
    refreshCount += 1;
    const s2 = refreshCount >= 2 ? student2Refreshed : student2Initial;
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          ...SYNTHETIC_LATEST,
          students: [SYNTHETIC_LATEST.students[0], s2],
        },
      }),
    });
  });

  // 1. Direct ?tab=help load (Home never renders)
  await page.goto('/?tab=help');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();
  await expect(page.getByRole('heading', { name: 'Help & Progress' })).toBeVisible();
  await expect(page.locator('[data-help-stat="classes"] b')).toHaveText('3');
  await expect(page.locator('#helpWeakClassesList > li')).toHaveCount(3);
  await expect(page.locator('#helpWeakClassesList')).toContainText('Spanish 2');

  // Tapping a Weakest classes row still opens its Class sheet
  await page.locator('#helpWeakClassesList .help-class-row', { hasText: 'Spanish 2' }).click();
  await expect(page.locator('#glanceDrawer')).toHaveClass(/open/);
  await expect(page.locator('#glanceDrawerTitle')).toHaveText('Spanish 2');
  await page.locator('#glanceClose').click();

  // 2. Switch to Student 2 while still on Help (Home still never rendered for Student 2;
  //    progressDoc only has Student 1, so Student 2 must NOT see Student 1's progress or graphs!)
  await page.locator('#kidSwitch button', { hasText: 'Student 2' }).click();
  await expect(page.locator('[data-help-stat="classes"] b')).toHaveText('1');
  await expect(page.locator('#helpWeakClassesList > li')).toHaveCount(1);
  await expect(page.locator('#helpWeakClassesList')).toContainText('Geometry');
  await expect(page.locator('#inlineProgress')).toContainText('No progress history yet for Student 2.');
  await expect(page.locator('#inlineProgress')).not.toContainText('Physics dropped');
  await expect(page.locator('#inlineProgress svg.spark')).toHaveCount(0);

  // Switch to Home for Student 2 -> must NOT borrow Student 1's Was/now lines either
  await page.locator('#tabNav [data-tab="home"]').click();
  await expect(page.locator('#mainContent')).not.toContainText('Was 87%');
  await expect(page.locator('#mainContent')).not.toContainText('Was 89.6%');
  await page.locator('#tabNav [data-tab="help"]').click();

  // 3. Refresh while on Help -> updates Weakest classes from fresh payload
  await page.locator('#refreshBtn').click();
  await expect(page.locator('#helpWeakClassesList')).toContainText('World History');
  await expect(page.locator('#helpWeakClassesList')).not.toContainText('Geometry');
  await expect(page.locator('[data-help-stat="classes"] b')).toHaveText('1');
  await expect(page.locator('#inlineProgress')).toContainText('No progress history yet for Student 2.');
});

const CLASS_CARD_LAYOUT_CASES = [
  { name: 'laptop-1280x800', width: 1280, height: 800, hasTouch: false, expectedHtmlFs: 16, minFs: 15, fine: true },
  { name: 'laptop-1366x768', width: 1366, height: 768, hasTouch: false, expectedHtmlFs: 16, minFs: 15, fine: true },
  { name: 'laptop-1440x900', width: 1440, height: 900, hasTouch: false, expectedHtmlFs: 16, minFs: 15, fine: true },
  { name: 'phone-390x844', width: 390, height: 844, hasTouch: true, expectedHtmlFs: 16, minFs: 15, fine: false },
  { name: 'phone-320x568', width: 320, height: 568, hasTouch: true, expectedHtmlFs: 16, minFs: 15, fine: false },
  { name: 'car-1920x1080', width: 1920, height: 1080, hasTouch: true, expectedHtmlFs: 22, minFs: 17, fine: false },
];

for (const vc of CLASS_CARD_LAYOUT_CASES) {
  test.describe(`class card geometry ${vc.name}`, () => {
    test.use({ hasTouch: vc.hasTouch });
    test(`class cards never overflow or collide name with % at ${vc.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vc.width, height: vc.height });
      await mountSyntheticRoutes(page);

      const tightClasses = [
        {
          period: 1, course_name: 'Alg II Bus Mang', teacher: 'Teacher A', percent: '74', mark: 'C',
          urgency: 'watch', delta_7d: -2.3, pct_history: [76.3, 75.0, 74.0],
          missing_count: 0, missing: [], awaiting_count: 8, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
        {
          period: 2, course_name: 'Intro Bio&Chem Lab', teacher: 'Teacher B', percent: '76', mark: 'C',
          urgency: 'watch', delta_7d: -1.0, pct_history: [77.0, 76.0],
          missing_count: 0, missing: [], awaiting_count: 4, awaiting: [],
          upcoming: [{ title: 'Essay', due_date: '12/18/2026', points_possible: 20 }],
          recent: [], assignments: [],
        },
        {
          period: 3, course_name: 'Sample 9/Lab', teacher: 'Teacher C', percent: '88', mark: 'B+',
          urgency: 'ok', delta_7d: 0.0, pct_history: [88.0, 88.0],
          missing_count: 0, missing: [], awaiting_count: 1, awaiting: [],
          upcoming: [{ title: 'Lab', due_date: '12/19/2026', points_possible: 25 }],
          recent: [], assignments: [],
        },
        {
          period: 4, course_name: 'SampleChem/Bio', teacher: 'Teacher D', percent: '82', mark: 'B-',
          urgency: 'ok', delta_7d: 0.0, pct_history: [82.0, 82.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
        {
          period: 5, course_name: 'Sample Seminar 7', teacher: 'Teacher E', percent: '94', mark: 'A',
          urgency: 'ok', delta_7d: 0.0, pct_history: [94.0, 94.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
        {
          period: 6, course_name: 'APEnvironmentalScienceHonors', teacher: 'Teacher F', percent: '89', mark: 'B+',
          urgency: 'ok', delta_7d: 0.0, pct_history: [89.0, 89.0],
          missing_count: 0, missing: [], awaiting_count: 0, awaiting: [],
          upcoming: [], recent: [], assignments: [],
        },
      ];

      await page.route('**/v1/grades/latest', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            latest: {
              ...SYNTHETIC_LATEST,
              last_updated: new Date().toISOString(),
              students: [
                {
                  ...SYNTHETIC_LATEST.students[0],
                  classes: tightClasses.map((c) => ({
                    period: c.period, course_name: c.course_name, teacher: c.teacher, percent: c.percent, mark: c.mark,
                  })),
                  view: { classes: tightClasses },
                },
              ],
            },
          }),
        })
      );
      await page.route('**/v1/docs/aeries/progress', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            doc: {
              as_of: '2026-12-13',
              students: [
                {
                  sn: '1001',
                  name: 'Student 1',
                  summary: '',
                  classes: [
                    {
                      course: 'Alg II Bus Mang',
                      letter: 'C',
                      percent: 74,
                      was_now: { text: 'was C 76% Dec 9 → now C 74%', direction: 'down' },
                      series: [{ date: '2026-12-09', pct: 76 }, { date: '2026-12-13', pct: 74 }],
                    },
                    {
                      course: 'Intro Bio&Chem Lab',
                      letter: 'C',
                      percent: 76,
                      was_now: { text: 'was C 77% Dec 10 → now C 76%', direction: 'down' },
                      series: [{ date: '2026-12-10', pct: 77 }, { date: '2026-12-13', pct: 76 }],
                    },
                  ],
                },
              ],
            },
          }),
        })
      );

      await page.goto('/');
      await page.locator('#pinInput').fill(FIXTURE_PIN);
      await page.locator('#unlockBtn').click();
      await expect(page.locator('.class-card')).toHaveCount(6);
      await expect(page.locator('.cc-was', { hasText: 'was C 76% Dec 9 → now C 74%' })).toBeVisible();
      await expect(page.locator('.cc-was', { hasText: 'was C 77% Dec 10 → now C 76%' })).toBeVisible();

      const htmlFs = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize));
      expect(htmlFs).toBe(vc.expectedHtmlFs);
      await assertMinFontSize(page, vc.minFs);

      const geometryIssues = await page.evaluate((isFine) => {
        const issues = [];
        for (const card of document.querySelectorAll('.class-card')) {
          const cr = card.getBoundingClientRect();
          const title = card.querySelector('.cc-body h3');
          const pct = card.querySelector('.cc-pct');
          const course = title ? title.textContent.trim() : '(unknown)';
          // Class titles must ALWAYS show in full on every screen (never clamped or ellipsized)
          if (title) {
            const ts = getComputedStyle(title);
            if (ts.webkitLineClamp && ts.webkitLineClamp !== 'none') {
              issues.push(`title is line-clamped on "${course}" (${ts.webkitLineClamp})`);
            }
            if (ts.textOverflow === 'ellipsis') {
              issues.push(`title has ellipsis on "${course}"`);
            }
            if (title.scrollHeight > title.clientHeight + 1.5) {
              issues.push(`title is clipped vertically on "${course}" (scrollH=${Math.round(title.scrollHeight)}, clientH=${Math.round(title.clientHeight)})`);
            }
          }
          if (isFine) {
            if (card.scrollWidth > card.clientWidth + 1.5) {
              issues.push(`card horizontal overflow on "${course}" (${Math.round(card.scrollWidth - card.clientWidth)}px)`);
            }
            for (const el of card.querySelectorAll('.ring, .cc-body, .cc-body h3, .trend, .cc-pct, .cc-foot, .cc-was, .cc-meta')) {
              const r = el.getBoundingClientRect();
              if (r.width <= 0 || r.height <= 0) continue;
              if (r.right > cr.right + 1.5) {
                issues.push(`"${el.className || el.tagName}" overflows right edge of "${course}" by ${Math.round(r.right - cr.right)}px`);
              }
              if (r.left < cr.left - 1.5) {
                issues.push(`"${el.className || el.tagName}" overflows left edge of "${course}" by ${Math.round(cr.left - r.left)}px`);
              }
              if (r.bottom > cr.bottom + 1.5) {
                issues.push(`"${el.className || el.tagName}" overflows bottom edge of "${course}" by ${Math.round(r.bottom - cr.bottom)}px`);
              }
              if (el.scrollWidth > el.clientWidth + 1.5) {
                issues.push(`"${el.className || el.tagName}" clipped horizontally in "${course}" (${Math.round(el.scrollWidth - el.clientWidth)}px)`);
              }
            }
            if (title && pct) {
              const tr = title.getBoundingClientRect();
              const pr = pct.getBoundingClientRect();
              const verticallyOverlaps = tr.top < pr.bottom - 1 && pr.top < tr.bottom - 1;
              if (verticallyOverlaps && tr.right > pr.left + 0.5) {
                issues.push(`title overlaps % on "${course}" (titleRight=${Math.round(tr.right)}, pctLeft=${Math.round(pr.left)})`);
              }
            }
          }
        }
        return issues;
      }, vc.fine);
      expect(geometryIssues).toEqual([]);

      // Extract exact visual lines for every class-card title via Range.getClientRects()
      const titleLinesMap = await page.evaluate(() => {
        const out = {};
        for (const h3 of document.querySelectorAll('.class-card .cc-body h3')) {
          const full = h3.textContent.trim();
          const lines = [];
          const walker = document.createTreeWalker(h3, NodeFilter.SHOW_TEXT);
          let tn;
          while ((tn = walker.nextNode())) {
            const t = tn.textContent || '';
            for (let i = 0; i < t.length; i++) {
              const r = document.createRange();
              r.setStart(tn, i);
              r.setEnd(tn, i + 1);
              const rect = r.getBoundingClientRect();
              if (rect.width <= 0 && rect.height <= 0) continue;
              let line = lines.find((l) => Math.abs(l.top - rect.top) < 4);
              if (!line) {
                line = { top: rect.top, text: '' };
                lines.push(line);
              }
              line.text += t[i];
            }
          }
          lines.sort((a, b) => a.top - b.top);
          out[full] = lines.map((l) => l.text.trim()).filter(Boolean);
        }
        return out;
      });

      // At 1280, 1366, and 1440 fine pointer, every normal word must land intact on a single visual line
      if (vc.fine) {
        const wholeWordChecks = [
          ['Intro Bio&Chem Lab', ['Intro', 'Bio', 'Chem', 'Lab']],
          ['Sample Seminar 7', ['Sample', 'Seminar']],
          ['Sample 9/Lab', ['Sample', '9', 'Lab']],
          ['SampleChem/Bio', ['SampleChem', 'Bio']],
        ];
        for (const [course, words] of wholeWordChecks) {
          const lines = titleLinesMap[course] || [];
          expect(lines.length, `expected visual lines for "${course}" at ${vc.name}`).toBeGreaterThan(0);
          for (const word of words) {
            expect(
              lines.some((line) => line.includes(word)),
              `word "${word}" split across lines in "${course}" at ${vc.name}: ${JSON.stringify(lines)}`
            ).toBe(true);
          }
        }
      }

      // Coarse pointer never inserts <wbr>. These are the measured wraps of the synthetic titles.
      if (vc.name === 'phone-390x844') {
        expect(titleLinesMap['Intro Bio&Chem Lab']).toEqual(['Intro Bio&Chem', 'Lab']);
        expect(titleLinesMap['Sample 9/Lab']).toEqual(['Sample 9/Lab']);
        expect(titleLinesMap['SampleChem/Bio']).toEqual(['SampleChem/Bio']);
        expect(titleLinesMap['Sample Seminar 7']).toEqual(['Sample Seminar 7']);
      } else if (vc.name === 'phone-320x568') {
        expect(titleLinesMap['Intro Bio&Chem Lab']).toEqual(['Intro', 'Bio&Chem', 'Lab']);
        expect(titleLinesMap['Sample 9/Lab']).toEqual(['Sample', '9/Lab']);
        expect(titleLinesMap['SampleChem/Bio']).toEqual(['SampleChem/Bio']);
      } else if (vc.name === 'car-1920x1080') {
        expect(titleLinesMap['Intro Bio&Chem Lab']).toEqual(['Intro Bio&Chem', 'Lab']);
        expect(titleLinesMap['Sample 9/Lab']).toEqual(['Sample 9/Lab']);
        expect(titleLinesMap['SampleChem/Bio']).toEqual(['SampleChem/Bio']);
        expect(titleLinesMap['Sample Seminar 7']).toEqual(['Sample Seminar', '7']);
      }

      // Guard exact phone (390x844 touch) and car (1920x1080 touch) baseline values from main
      if (vc.name === 'phone-390x844' || vc.name === 'car-1920x1080') {
        const baseline = await page.evaluate(() => {
          const h1 = document.querySelector('.page-head h1');
          const cards = [...document.querySelectorAll('.class-card')];
          const firstTitle = cards[0].querySelector('.cc-body h3');
          const firstPct = cards[0].querySelector('.cc-pct');
          const firstWas = cards[0].querySelector('.cc-was');
          const seminarCard = cards.find((c) => c.querySelector('.cc-body h3').textContent.includes('Sample Seminar'));
          const tabNav = document.getElementById('tabNav');
          return {
            h1Fs: parseFloat(getComputedStyle(h1).fontSize),
            titleFs: parseFloat(getComputedStyle(firstTitle).fontSize),
            pctFs: parseFloat(getComputedStyle(firstPct).fontSize),
            wasFs: parseFloat(getComputedStyle(firstWas).fontSize),
            card0H: Math.round(cards[0].getBoundingClientRect().height),
            card1H: Math.round(cards[1].getBoundingClientRect().height),
            seminarH: Math.round(seminarCard.getBoundingClientRect().height),
            wasBottom: firstWas.getBoundingClientRect().bottom,
            tabNavTop: tabNav.getBoundingClientRect().top,
          };
        });
        if (vc.name === 'phone-390x844') {
          expect(baseline.h1Fs).toBeCloseTo(23.2, 1);
          expect(baseline.titleFs).toBeCloseTo(19, 1);
          expect(baseline.pctFs).toBeCloseTo(32, 1);
          expect(baseline.wasFs).toBeCloseTo(15, 1);
          expect(baseline.card0H).toBeLessThanOrEqual(172);
          expect(baseline.card1H).toBeLessThanOrEqual(172);
          expect(baseline.seminarH).toBeLessThanOrEqual(172);
          expect(baseline.wasBottom, 'first card was/now line must not be covered by bottom tab bar at 390').toBeLessThanOrEqual(baseline.tabNavTop);
        } else {
          expect(baseline.h1Fs).toBeCloseTo(55, 1);
          expect(baseline.titleFs).toBeCloseTo(26.125, 2);
          expect(baseline.pctFs).toBeCloseTo(44, 1);
          expect(baseline.wasFs).toBeCloseTo(20.779, 1);
          expect(baseline.card0H).toBe(206);
          expect(baseline.card1H).toBe(206);
          expect(baseline.seminarH).toBe(173);
        }
      }

      if (process.env.CAPTURE_ARTIFACTS === '1') {
        fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
        if (vc.name === 'laptop-1280x800') {
          await page.screenshot({ path: path.join(ARTIFACT_DIR, 'after-tight-cards-laptop-1280x800.png'), fullPage: false });
        } else if (vc.name === 'laptop-1440x900') {
          await page.screenshot({ path: path.join(ARTIFACT_DIR, 'after-tight-cards-laptop-1440x900.png'), fullPage: false });
        } else if (vc.name === 'phone-390x844') {
          await page.screenshot({ path: path.join(ARTIFACT_DIR, 'after-tight-cards-phone-390x844.png'), fullPage: false });
        } else if (vc.name === 'car-1920x1080') {
          await page.screenshot({ path: path.join(ARTIFACT_DIR, 'after-tight-cards-car-1920x1080.png'), fullPage: false });
        }
      }
    });
  });
}

async function classTitleSnapshots(page) {
  return page.evaluate(() => {
    const out = {};
    for (const h3 of document.querySelectorAll('.class-card .cc-body h3')) {
      const full = h3.textContent.trim();
      const lines = [];
      const walker = document.createTreeWalker(h3, NodeFilter.SHOW_TEXT);
      let tn;
      while ((tn = walker.nextNode())) {
        const t = tn.textContent || '';
        for (let i = 0; i < t.length; i++) {
          const r = document.createRange();
          r.setStart(tn, i);
          r.setEnd(tn, i + 1);
          const rect = r.getBoundingClientRect();
          if (rect.width <= 0 && rect.height <= 0) continue;
          let line = lines.find((l) => Math.abs(l.top - rect.top) < 4);
          if (!line) {
            line = { top: rect.top, text: '' };
            lines.push(line);
          }
          line.text += t[i];
        }
      }
      lines.sort((a, b) => a.top - b.top);
      out[full] = {
        html: h3.innerHTML,
        lines: lines.map((l) => l.text.trim()).filter(Boolean),
      };
    }
    return out;
  });
}

test.describe('fine-pointer matchMedia re-render', () => {
  test.use({ hasTouch: false });
  test('resizing below 900px drops <wbr> and restores it above 900px', async ({ page }) => {
    const breakNames = [
      { period: 1, course_name: 'Intro Bio&Chem Lab', teacher: 'Teacher B', percent: '76', mark: 'C' },
      { period: 2, course_name: 'Sample 9/Lab', teacher: 'Teacher C', percent: '88', mark: 'B+' },
      { period: 3, course_name: 'SampleChem/Bio', teacher: 'Teacher D', percent: '82', mark: 'B-' },
      { period: 4, course_name: 'Sample Seminar 7', teacher: 'Teacher E', percent: '94', mark: 'A' },
    ];
    await mountSyntheticRoutes(page);
    await page.route('**/v1/grades/latest', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          latest: {
            ...SYNTHETIC_LATEST,
            last_updated: new Date().toISOString(),
            students: [
              {
                ...SYNTHETIC_LATEST.students[0],
                classes: breakNames,
                view: {
                  classes: breakNames.map((c) => ({
                    ...c,
                    urgency: 'ok',
                    delta_7d: 0,
                    pct_history: [],
                    missing_count: 0,
                    missing: [],
                    awaiting_count: 0,
                    awaiting: [],
                    upcoming: [],
                    recent: [],
                    assignments: [],
                  })),
                },
              },
            ],
          },
        }),
      })
    );
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto('/');
    await page.locator('#pinInput').fill(FIXTURE_PIN);
    await page.locator('#unlockBtn').click();
    await expect(page.locator('.class-card')).toHaveCount(4);

    const wide = await classTitleSnapshots(page);
    expect(wide['Intro Bio&Chem Lab'].html).toContain('<wbr>');
    expect(wide['Sample 9/Lab'].html).toContain('<wbr>');
    expect(wide['SampleChem/Bio'].html).toContain('<wbr>');
    expect(wide['Sample Seminar 7'].html).not.toContain('<wbr>');

    await page.setViewportSize({ width: 800, height: 800 });
    await expect.poll(async () => (await classTitleSnapshots(page))['Intro Bio&Chem Lab'].html).not.toContain('<wbr>');
    const narrow = await classTitleSnapshots(page);
    for (const snap of Object.values(narrow)) {
      expect(snap.html).not.toContain('<wbr>');
    }
    // Fresh-load line breaks at 800x800 fine pointer (single column, no <wbr>).
    expect(narrow['Intro Bio&Chem Lab'].lines).toEqual(['Intro Bio&Chem Lab']);
    expect(narrow['Sample 9/Lab'].lines).toEqual(['Sample 9/Lab']);
    expect(narrow['SampleChem/Bio'].lines).toEqual(['SampleChem/Bio']);
    expect(narrow['Sample Seminar 7'].lines).toEqual([
      'Sample Seminar 7',
    ]);

    await page.setViewportSize({ width: 1280, height: 800 });
    await expect.poll(async () => (await classTitleSnapshots(page))['Sample 9/Lab'].html).toContain('<wbr>');
    const wideAgain = await classTitleSnapshots(page);
    expect(wideAgain['Intro Bio&Chem Lab'].html).toContain('<wbr>');
    expect(wideAgain['SampleChem/Bio'].html).toContain('<wbr>');
    expect(wideAgain['Intro Bio&Chem Lab'].lines).toEqual(wide['Intro Bio&Chem Lab'].lines);
    expect(wideAgain['Sample 9/Lab'].lines).toEqual(wide['Sample 9/Lab'].lines);
  });
});
