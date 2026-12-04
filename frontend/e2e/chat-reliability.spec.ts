/**
 * Chat keeps its view in step with what the server saved, and stays inside the window:
 * - a long conversation scrolls inside the chat, never the page (desktop and phone);
 * - Stop pressed before the server confirms the question still shows the question and
 *   what was saved, and matches the conversation after a reload;
 * - a refused regenerate keeps the answer it would have replaced;
 * - a question handed over from the home page that fails isn't asked again on reload;
 * - toasts don't cover the composer's Send and Stop buttons.
 */
import { expect, test, type Page } from '@playwright/test'

import { registerAndSignIn, uniqueEmail } from './support.ts'

async function pageOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.scrollingElement!.scrollHeight - window.innerHeight)
}

test('the conversation stays in step with the server and inside the window', async ({ page, baseURL }) => {
  test.setTimeout(240_000)
  await page.setViewportSize({ width: 1440, height: 900 })
  await registerAndSignIn(page, baseURL ?? 'http://localhost:5173', 'Rel Iable', uniqueEmail('reliable'))
  await page.getByRole('region', { name: 'Getting started' }).getByRole('button', { name: 'Try sample documents' }).click()
  await expect(page.getByText('Sample documents added.')).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Main' })
  await nav.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('row', { name: /Master Services Agreement/ }).getByText('Ready')).toBeVisible({ timeout: 90_000 })

  // A failed hand-over from the home page: the question comes back to the composer, and a
  // reload doesn't ask it again.
  let creates = 0
  await page.route('**/api/v1/workspaces/*/conversations', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    creates += 1
    return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Try again shortly.', code: 'unavailable' }) })
  })
  await nav.getByRole('link', { name: 'Home' }).click()
  const home = page.getByRole('search', { name: 'Ask your documents' })
  await home.getByLabel('Ask anything about your documents').fill('Who are the parties?')
  await home.getByRole('button', { name: 'Ask' }).click()
  const composer = page.getByLabel('Ask a question about your documents')
  await expect(composer).toHaveValue('Who are the parties?')
  expect(creates).toBe(1)
  // The error toast sits above the composer, not over its Send button.
  const toast = page.locator('.toast').first()
  await expect(toast).toBeVisible()
  const [t, send] = [await toast.boundingBox(), await page.getByRole('button', { name: 'Send question' }).boundingBox()]
  expect(t && send && t.y + t.height <= send.y).toBe(true)
  await page.reload()
  await expect(composer).toBeVisible()
  await page.waitForTimeout(1500)
  expect(creates).toBe(1)
  await page.unroute('**/api/v1/workspaces/*/conversations')

  // A long conversation scrolls inside the chat; the page itself doesn't move.
  const answers = page.getByRole('article', { name: 'Answer' })
  for (let i = 1; i <= 5; i++) {
    await composer.fill(`Question ${i}: how much notice is needed for non-renewal?`)
    await composer.press('Enter')
    await expect(answers).toHaveCount(i, { timeout: 90_000 })
    await expect(answers.last().getByRole('button', { name: 'Copy' })).toBeVisible({ timeout: 90_000 })
  }
  expect(await pageOverflow(page)).toBeLessThanOrEqual(1)
  const composerBox = await page.locator('.composer').boundingBox()
  expect((composerBox?.y ?? 0) + (composerBox?.height ?? 0)).toBeLessThanOrEqual(900)
  // With the source preview open, too.
  await answers.last().getByRole('button', { name: /^Preview / }).first().click()
  await expect(page.getByRole('region', { name: 'Source preview' })).toBeVisible()
  expect(await pageOverflow(page)).toBeLessThanOrEqual(1)
  await page.getByRole('button', { name: 'Close source preview' }).click()

  // Stop before the server has confirmed the question: hold the request back, press Stop.
  await page.route('**/conversations/*/messages', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    await new Promise((resolve) => setTimeout(resolve, 1500))
    return route.continue()
  })
  await composer.fill('What is the effective date?')
  await composer.press('Enter')
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
  // The question stays, and the stream ends with what the server saved for it.
  await expect(page.getByText('What is the effective date?', { exact: true })).toBeVisible()
  await expect(answers).toHaveCount(6, { timeout: 30_000 })
  await expect(page.getByRole('button', { name: 'Send question' })).toBeVisible()
  await page.unroute('**/conversations/*/messages')
  await page.reload()
  await expect(answers).toHaveCount(6, { timeout: 30_000 })
  await expect(page.getByText('What is the effective date?', { exact: true })).toBeVisible()

  // A refused regenerate keeps the answer.
  await page.route('**/messages/*/regenerate', (route) =>
    route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'An answer is already being generated.', code: 'reply_in_progress' }),
    }),
  )
  await answers.last().getByRole('button', { name: 'Regenerate' }).click()
  await expect(page.getByText(/still being generated/)).toBeVisible()
  await expect(answers).toHaveCount(6)
  await page.unroute('**/messages/*/regenerate')

  // Phone width: still no page scroll.
  await page.setViewportSize({ width: 390, height: 800 })
  await page.waitForTimeout(500)
  expect(await pageOverflow(page)).toBeLessThanOrEqual(1)
})
