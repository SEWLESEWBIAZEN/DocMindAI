import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { setTheme } from '../lib/theme'
import { ThemeSwitch } from './ThemeSwitch'

afterEach(() => setTheme('system'))

describe('ThemeSwitch', () => {
  it('shows the current choice and switches the whole page', async () => {
    render(<ThemeSwitch />)
    const group = screen.getByRole('group', { name: 'Theme' })
    expect(screen.getByRole('button', { name: 'Use device theme' })).toHaveAttribute('aria-pressed', 'true')
    expect(group).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Dark theme' }))
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    expect(window.localStorage.getItem('documind.theme')).toBe('dark') // read by public/theme.js
    expect(screen.getByRole('button', { name: 'Dark theme' })).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: 'Use device theme' }))
    expect(document.documentElement).not.toHaveAttribute('data-theme')
    expect(window.localStorage.getItem('documind.theme')).toBeNull()
  })

  it('on narrow screens, one button moves to the next choice', async () => {
    setTheme('light')
    render(<ThemeSwitch />)
    const cycle = screen.getByRole('button', { name: /^Theme: light theme\. Switch to dark theme/ })
    await userEvent.click(cycle)
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    await userEvent.click(screen.getByRole('button', { name: /^Theme: dark theme\. Switch to use device theme/ }))
    expect(document.documentElement).not.toHaveAttribute('data-theme')
  })
})
