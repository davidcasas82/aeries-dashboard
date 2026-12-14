const { test, expect } = require('@playwright/test');

// Synthetic fixture PIN from the verification harness. Not a household PIN.
const FIXTURE_PIN = '246801';

test('renders class cards cleanly with non-empty view.classes and zero console errors', async ({ page }) => {
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => {
    pageErrors.push(String(err));
  });

  await page.route('**/v1/grades/insights', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ insights: { students: {} } }) });
  });
  await page.route('**/v1/docs/aeries/progress', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: { students: [] } }) });
  });
  await page.route('**/v1/docs/aeries/work', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ doc: { students: [] } }) });
  });
  await page.route('**/v1/grades/latest', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        latest: {
          last_updated: '2026-12-13T16:48:00-08:00',
          summer_break: false,
          students: [
            {
              sn: '1001',
              name: 'Student 1',
              classes: [
                { period: 1, course_name: 'English 10', teacher: 'Teacher A', percent: '93', mark: 'A' },
                { period: 2, course_name: 'Physics', teacher: 'Teacher B', percent: '84', mark: 'B' },
              ],
              view: {
                classes: [
                  {
                    period: 1,
                    course_name: 'English 10',
                    teacher: 'Teacher A',
                    percent: '93',
                    mark: 'A',
                    urgency: 'strong',
                    delta_7d: 0.2,
                    pct_history: [92.8, 93.0],
                    missing_count: 0,
                    missing: [],
                    awaiting_count: 0,
                    awaiting: [],
                    upcoming: [
                      {
                        name: 'Essay Draft',
                        description: 'Essay Draft',
                        due_date: '12/18/2026',
                        points_possible: 20,
                      },
                    ],
                    recent: [],
                    assignments: [
                      {
                        name: 'Essay Draft',
                        description: 'Essay Draft',
                        due_date: '12/18/2026',
                        points_possible: 20,
                      },
                    ],
                  },
                  {
                    period: 2,
                    course_name: 'Physics',
                    teacher: 'Teacher B',
                    percent: '84',
                    mark: 'B',
                    urgency: 'watch',
                    delta_7d: -3.0,
                    pct_history: [87.0, 84.0],
                    missing_count: 1,
                    missing: [
                      {
                        name: 'Problem Set 4.2',
                        description: 'Problem Set 4.2',
                        due_date: '12/11/2026',
                        aeries_missing: true,
                        points_possible: 10,
                      },
                    ],
                    awaiting_count: 0,
                    awaiting: [],
                    upcoming: [],
                    recent: [],
                    assignments: [
                      {
                        name: 'Problem Set 4.2',
                        description: 'Problem Set 4.2',
                        due_date: '12/11/2026',
                        aeries_missing: true,
                        points_possible: 10,
                      },
                    ],
                  },
                ],
              },
            },
          ],
        },
      }),
    });
  });

  await page.goto('/');
  await page.locator('#pinInput').fill(FIXTURE_PIN);
  await page.locator('#unlockBtn').click();

  await expect(page.getByRole('heading', { name: 'Current standing' })).toBeVisible();
  const cards = page.locator('.glance-grade, .class-card');
  await expect(cards).toHaveCount(2);
  await expect(cards.filter({ hasText: 'English 10' })).toBeVisible();
  await expect(cards.filter({ hasText: 'Physics' })).toBeVisible();

  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
