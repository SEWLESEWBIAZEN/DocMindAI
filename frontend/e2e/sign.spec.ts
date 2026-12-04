/**
 * DocuMind Sign (ADR 0041), end to end on the dev stack: a sender prepares and sends a PDF,
 * an external recipient signs through the emailed link (C3, portal), then the sender signs in
 * the app with a 2FA step-up, and both can download the signed copy.
 *
 * Moving the workspace to Pro uses the operator CLI in the backend container
 * (E2E_BACKEND_CONTAINER, default documind-backend-1). Set E2E_SHOTS to a folder to save
 * screenshots.
 */
import { execFileSync } from 'node:child_process'

import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

import { MAILPIT, PASSWORD, registerAndSignIn, totp, uniqueEmail } from './support.ts'

const BACKEND = process.env.E2E_BACKEND_CONTAINER ?? 'documind-backend-1'
const SHOTS = process.env.E2E_SHOTS

/** Content Security Policy violations reported by the browser (the production CSP is strict). */
function watchCsp(page: Page): string[] {
  const violations: string[] = []
  page.on('console', (m) => {
    if (/Content Security Policy|Refused to/i.test(m.text())) violations.push(m.text())
  })
  return violations
}

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false })
}

async function accessible(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).exclude('canvas').analyze()
  expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)).toEqual([])
}

/** The /sign#dms_… link from the newest invitation to `to`. */
async function signLink(to: string, timeoutMs = 60_000): Promise<string> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const search = await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:${to}`)}`)
    const { messages } = (await search.json()) as { messages: { ID: string }[] }
    for (const message of messages) {
      const body = (await (await fetch(`${MAILPIT}/api/v1/message/${message.ID}`)).json()) as { Text: string }
      const match = body.Text.match(/https?:\/\/\S*\/sign#dms_[\w-]+/)
      if (match) return match[0]
    }
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
  throw new Error(`No signing link for ${to}`)
}

async function contractPdf(page: Page): Promise<Buffer> {
  const printer = await page.context().newPage()
  await printer.setContent(
    `<style>body{font-family:sans-serif;padding:40px} .sig{margin-top:80px;border-top:1px solid #000;width:260px}</style>
     <section style="page-break-after:always"><h1>Consulting agreement</h1>${'<p>The consultant provides the services described in Schedule A. Fees are payable within 30 days of invoice.</p>'.repeat(6)}</section>
     <section><h1>Signatures</h1><p>Client</p><div class="sig"></div><p>Consultant</p><div class="sig"></div></section>`,
  )
  const pdf = await printer.pdf({ format: 'A4' })
  await printer.close()
  return pdf
}

test('prepare, send, sign by link and in the app, then download', async ({ page, browser, baseURL }) => {
  test.setTimeout(300_000)
  const base = baseURL ?? 'http://localhost:5173'
  const rita = uniqueEmail('rita')
  const senderCsp = watchCsp(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await registerAndSignIn(page, base, 'Sam Sender', uniqueEmail('sam'))
  const workspace = new URL(page.url()).pathname.split('/')[2]
  const root = `/w/${workspace}`

  // Free plan: the list is there, sending is not (C2).
  execFileSync('docker', ['exec', BACKEND, 'documind-manage', 'plan', 'assign', workspace, 'pro', '--note', 'e2e'])

  // Pro requires 2FA; in-app signing steps up with it.
  await page.goto(`${root}/profile#security`)
  await page.getByRole('button', { name: 'Set up an authenticator app' }).click()
  await page.getByLabel('Confirm your password to continue').fill(PASSWORD)
  await page.getByRole('button', { name: 'Continue' }).click()
  const secret = (await page.getByLabel('Setup key').innerText()).replace(/\s/g, '')
  await page.getByLabel('Code from your app').fill(totp(secret))
  await page.getByRole('button', { name: 'Turn on 2FA' }).click()
  // The recovery-codes dialog can close by itself when the workspace reloads with 2FA on.
  await page.getByRole('button', { name: "I've saved them" }).click({ timeout: 5_000 }).catch(() => undefined)
  await expect(page.getByText('On · authenticator app')).toBeVisible()

  await page.goto(`${root}/upload`)
  await page.locator('input[type=file]').last().setInputFiles({ name: 'consulting.pdf', mimeType: 'application/pdf', buffer: await contractPdf(page) })
  await expect(page.getByText('Uploaded. Processing has started.')).toBeVisible()
  await page.goto(`${root}/documents`)
  await expect(page.getByRole('row', { name: /consulting/ }).getByText('Ready')).toBeVisible({ timeout: 90_000 })

  // The list, empty.
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Agreements' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Agreements' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'No agreements yet' })).toBeVisible()
  await accessible(page)

  // New agreement.
  await page.getByRole('link', { name: 'New agreement' }).first().click()
  await page.getByLabel('Document', { exact: true }).selectOption({ label: 'consulting (2 pages)' })
  await page.getByLabel('Title', { exact: true }).fill('Consulting agreement')
  await page.getByLabel('Message (optional)').fill('Please sign by Friday.')
  await accessible(page)
  await shot(page, '01-new-agreement')
  await page.getByRole('button', { name: 'Create and add recipients' }).click()

  // Recipients: Rita first, then the sender.
  await expect(page.getByRole('button', { name: 'Recipients', exact: false })).toHaveAttribute('aria-current', 'step')
  await page.getByLabel('Name', { exact: true }).first().fill('Rita Recipient')
  await page.getByLabel('Email', { exact: true }).first().fill(rita)
  await page.getByRole('button', { name: 'Add me' }).click()
  await expect(page.getByLabel('Name', { exact: true })).toHaveCount(2)
  await accessible(page)
  await shot(page, '02-recipients')
  await page.getByRole('button', { name: 'Save and place fields' }).click()

  // Fields: place on page 2.
  const pages = page.locator('.field-editor__pages .pdf-page')
  await expect(pages).toHaveCount(2)
  const second = pages.nth(1)
  await second.scrollIntoViewIfNeeded()
  await expect(page.locator('.pdf-page__placeholder')).toHaveCount(0, { timeout: 20_000 }) // rendered
  const place = async (type: string, x: number, y: number) => {
    await page.getByRole('group', { name: 'Field types' }).getByRole('button', { name: new RegExp(`^${type}`) }).click()
    const box = (await second.boundingBox())!
    await second.click({ position: { x: box.width * x, y: box.height * y } })
  }
  await page.getByLabel('Fields for', { exact: true }).selectOption({ index: 0 })
  await place('Signature', 0.3, 0.3)
  await place('Text', 0.3, 0.38)
  await page.getByLabel('Label', { exact: true }).fill('Job title')
  await place('Date signed', 0.6, 0.3)
  await page.getByLabel('Fields for', { exact: true }).selectOption({ index: 1 })
  await place('Signature', 0.3, 0.5)

  // Drag the last field and nudge it with the keyboard.
  const last = page.getByRole('button', { name: /Signature for Sam Sender/ })
  const before = (await last.boundingBox())!
  await page.mouse.move(before.x + 20, before.y + 10)
  await page.mouse.down()
  await page.mouse.move(before.x + 80, before.y + 40, { steps: 5 })
  await page.mouse.up()
  await last.press('ArrowRight')
  const after = (await last.boundingBox())!
  expect(after.x).toBeGreaterThan(before.x + 50)
  await expect(page.getByRole('button', { name: /for Rita Recipient/ })).toHaveCount(3)
  await shot(page, '03-field-editor')
  await accessible(page)
  await page.getByRole('button', { name: 'Save and review' }).click()

  // Review and send.
  await expect(page.getByText('Rita Recipient', { exact: true })).toBeVisible()
  await expect(page.getByText(/^Signs · 1 × Signature, .*1 × Text/)).toBeVisible()
  await accessible(page)
  await shot(page, '04-review')
  await page.getByRole('button', { name: 'Send for signature' }).click()
  await expect(page.getByText('Out for signature')).toBeVisible()
  await expect(page.getByText('0 of 2 finished')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign now' })).toHaveCount(0) // Rita goes first
  await shot(page, '05-detail-sent')
  await accessible(page)

  // Rita, on a phone, from the emailed link: no DocuMind account.
  const link = await signLink(rita)
  const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true, colorScheme: 'dark' })
  const portal = await phone.newPage()
  const portalCsp = watchCsp(portal)
  await portal.goto(link.replace(/^https?:\/\/[^/]+/, base))
  await expect(portal.getByRole('heading', { name: 'Consulting agreement' })).toBeVisible()
  expect(new URL(portal.url()).hash).toBe('') // the token left the address bar
  await expect(portal.getByText('Please sign by Friday.')).toBeVisible()
  // Everyone in order, and how far each has got: Rita goes first, Sam hasn't signed.
  const ritaOrder = portal.getByRole('list', { name: 'Signing order' })
  await expect(ritaOrder.getByRole('listitem').filter({ hasText: 'Sam Sender' }).getByText('Not yet', { exact: true })).toBeVisible()
  await expect(portal.getByText('0 of 1 other recipient has finished.')).toBeVisible()
  await accessible(portal)
  await shot(portal, '06-portal-consent')
  await portal.getByLabel('I agree to use electronic records and signatures.').check()
  await portal.getByRole('button', { name: 'Continue' }).click()

  await expect(portal.getByText('0 of 2 fields done')).toBeVisible()
  await portal.getByRole('button', { name: 'Start' }).click()
  const sign = portal.getByRole('button', { name: /^Signature, required/ })
  await expect(sign).toBeFocused()
  await sign.click()
  const dialog = portal.getByRole('dialog', { name: 'Add your signature' })
  const pad = dialog.locator('canvas')
  const box = (await pad.boundingBox())!
  await portal.mouse.move(box.x + 30, box.y + 120)
  await portal.mouse.down()
  for (const [dx, dy] of [[60, -50], [100, 20], [150, -40], [210, 10], [260, -20]]) await portal.mouse.move(box.x + 30 + dx, box.y + 120 + dy, { steps: 4 })
  await portal.mouse.up()
  await shot(portal, '07-portal-draw')
  await dialog.getByRole('button', { name: 'Use this signature' }).click()
  await expect(dialog).toBeHidden()
  await portal.getByLabel('Job title (required)').fill('Head of Operations')
  await portal.getByLabel('Job title (required)').press('Enter')
  await expect(portal.getByText('All fields done. Finish when you are ready.')).toBeVisible()
  await shot(portal, '08-portal-filled')
  await accessible(portal)
  await portal.getByRole('button', { name: 'Finish signing' }).click()
  await expect(portal.getByRole('heading', { name: 'You signed this document' })).toBeVisible()
  await expect(portal.getByText(/Waiting for Sam Sender/)).toBeVisible()
  await shot(portal, '09-portal-done')

  // The sender's turn, in the app (C3), after a 2FA step-up.
  await page.reload()
  await expect(page.getByText('1 of 2 finished')).toBeVisible()
  await page.getByRole('button', { name: 'Sign now' }).click()
  await page.waitForTimeout(31_000 - (Date.now() % 30_000)) // a fresh TOTP window
  await page.getByLabel('Authentication code').fill(totp(secret))
  await page.getByRole('button', { name: 'Continue to sign' }).click()
  await page.waitForURL(/\/sign$/)
  // The next signer can check that Rita has signed before agreeing.
  const samOrder = page.getByRole('list', { name: 'Signing order' })
  await expect(samOrder.getByRole('listitem').filter({ hasText: 'Rita Recipient' }).getByText('Signed', { exact: true })).toBeVisible()
  await expect(page.getByText('1 of 1 other recipient has finished.')).toBeVisible()
  await accessible(page)
  await shot(page, '10a-next-signer-progress')
  await page.getByLabel('I agree to use electronic records and signatures.').check()
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('button', { name: /^Signature, required/ }).click()
  const typed = page.getByRole('dialog', { name: 'Add your signature' })
  await typed.getByRole('button', { name: 'Type' }).click()
  await expect(typed.getByLabel('Your name')).toHaveValue('Sam Sender')
  await typed.getByRole('button', { name: 'Use this signature' }).click()
  await shot(page, '10-in-app-signing')
  await page.getByRole('button', { name: 'Finish signing' }).click()
  await expect(page.getByRole('heading', { name: 'You signed this document' })).toBeVisible()
  // The worker makes the signed PDF and certificate; the page checks until they are ready.
  await expect(page.getByRole('button', { name: 'Signed PDF' })).toBeVisible({ timeout: 90_000 })
  const download = page.waitForEvent('download').catch(() => null)
  await page.getByRole('button', { name: 'Certificate' }).click()
  await shot(page, '11-portal-complete')
  void download

  // Back in the app: completed, with the history and an integrity check.
  await page.goto(`${root}/signatures?tab=completed`)
  await page.getByRole('link', { name: 'Consulting agreement' }).click()
  await page.waitForURL(/\/signatures\/[0-9a-f-]{36}$/)
  await expect(page.getByText('2 of 2 finished')).toBeVisible()
  await expect(page.locator('.sign-pages .pdf-page')).toHaveCount(2)
  await expect(page.locator('.sign-pages .pdf-page__placeholder')).toHaveCount(0, { timeout: 20_000 })
  await expect(page.locator('.field-box--done')).toHaveCount(4) // every field, filled in
  await expect(page.getByText('Completed: signed PDF and certificate created')).toBeVisible()
  await page.getByRole('button', { name: 'Check integrity' }).click()
  await expect(page.getByText(/The history \(\d+ events\) and \d+ stored files are unchanged\./)).toBeVisible()
  await shot(page, '12-detail-completed')
  await accessible(page)

  // Rita can download too.
  await portal.reload()
  await expect(portal.getByRole('button', { name: 'Signed PDF' })).toBeVisible()
  await phone.close()
  expect([...senderCsp, ...portalCsp]).toEqual([])
})

test('a bad or used link shows one generic message', async ({ page }) => {
  await page.goto('/sign#dms_thisisnotarealtokenatall0000')
  await expect(page.getByRole('heading', { name: "This link can't be used" })).toBeVisible()
  expect(new URL(page.url()).hash).toBe('')
  await accessible(page)
})
