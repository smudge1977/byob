const { test, expect } = require('@playwright/test');

test('forum and discussion load without falling back to the basic layout', async ({ page, isMobile }) => {
  const pageErrors = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  const fallback = page.getByText('Something went wrong while trying to load the full version of this site.');
  const checkLayout = async () => {
    await expect(fallback).not.toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
  };

  await page.goto('/');
  await expect(page.locator('.IndexPage')).toBeVisible();
  await checkLayout();
  await expect(page.getByText('Filter BYOB runs')).toBeVisible();
  await page.getByText('Filter BYOB runs').click();
  await expect(page.getByLabel('Model (exact)')).toBeVisible();
  await checkLayout();
  await page.getByLabel('Model (exact)').fill('layout-test-model');
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(page).toHaveURL(/filter/);
  await expect(page.locator('.IndexPage')).toBeVisible();
  await checkLayout();
  await page.getByText('Filter BYOB runs').click();
  await expect(page.getByLabel('Model (exact)')).toHaveValue('layout-test-model');
  await page.getByRole('button', { name: 'Clear', exact: true }).click();
  await expect(page).not.toHaveURL(/byob/);

  const discussion = page.locator('.DiscussionListItem-title').first();
  await expect(discussion).toBeVisible();
  await discussion.click();
  await expect(page.locator('.DiscussionPage')).toBeVisible();
  await expect(page.locator('.PostStream .Post').first()).toBeVisible();
  if (!isMobile) await expect(page.getByText('Filter BYOB runs')).toBeVisible();
  await checkLayout();
  await page.reload();
  await expect(page.locator('.DiscussionPage')).toBeVisible();
  await expect(page.locator('.PostStream .Post').first()).toBeVisible();
  await checkLayout();
  expect(pageErrors).toEqual([]);
});
