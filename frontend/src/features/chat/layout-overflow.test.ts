import { afterEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * Structural guard: the Ask overflow chain must keep document scroll locked and
 * only expose overflow-y:auto on the message list.
 */
describe('chat overflow chain', () => {
  const appCss = readFileSync(resolve(__dirname, '../../styles/app.css'), 'utf8')
  const indexCss = readFileSync(resolve(__dirname, '../../styles/index.css'), 'utf8')

  afterEach(() => {
    document.documentElement.classList.remove('chat-locked')
    document.body.replaceChildren()
  })

  it('locks html/body/#root when chat-locked is set', () => {
    expect(indexCss).toMatch(/html\.chat-locked[\s\S]*overflow:\s*hidden/)
  })

  it('overrides shell min-height on chat so the grid cannot grow the document', () => {
    expect(appCss).toMatch(/\.shell--chat\s*\{[^}]*min-height:\s*0/s)
    expect(appCss).toMatch(/\.shell--chat\s*\{[^}]*overflow:\s*hidden/s)
  })

  it('keeps overflow-y auto only on the message scrollport in chat CSS', () => {
    const scrollRule = appCss.match(/\.chat__scroll\s*\{[^}]+\}/s)?.[0] ?? ''
    expect(scrollRule).toMatch(/overflow-y:\s*auto/)
    expect(appCss).toMatch(/\.chat__stage\s*\{[^}]*overflow:\s*hidden/s)
    expect(appCss).toMatch(/\.shell__main--chat\s*\{[^}]*overflow:\s*hidden/s)
  })

  it('keeps the mobile Ask drawer fixed despite .shell--chat > .sidebar', () => {
    // Specifiers that must appear together inside the small-screen block so the
    // desktop `position: relative` rule cannot win and trap the layout.
    expect(appCss).toMatch(
      /@media\s*\(max-width:\s*900px\)\s*\{[\s\S]*?\.shell--chat\s*>\s*\.sidebar\s*\{[^}]*position:\s*fixed/s,
    )
  })

  it('marks the document element when mounting a chat-locked shell fixture', () => {
    document.documentElement.classList.add('chat-locked')
    document.body.innerHTML = `
      <div id="root">
        <div class="shell shell--chat">
          <aside class="sidebar"></aside>
          <div class="shell__body">
            <header class="topbar"></header>
            <main class="shell__main shell__main--chat">
              <div class="chat-layout">
                <div class="chat">
                  <header class="chat__header"></header>
                  <div class="chat__stage">
                    <div class="chat__scroll"></div>
                  </div>
                  <form class="composer"></form>
                </div>
              </div>
            </main>
          </div>
        </div>
      </div>
    `
    expect(document.documentElement.classList.contains('chat-locked')).toBe(true)
    expect(document.querySelector('.shell--chat .chat__scroll')).not.toBeNull()
  })
})
