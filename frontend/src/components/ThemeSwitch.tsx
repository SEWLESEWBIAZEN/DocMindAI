/**
 * Light, dark or the device's setting, for pages without an account menu (the website,
 * sign-in, status). The same choice as the app's menu: remembered per browser and applied
 * before the first paint (public/theme.js), so it carries over after signing in.
 */
import { setTheme, useTheme, type ThemeChoice } from '../lib/theme'
import { Icon, type IconName } from './ui'

const OPTIONS: { value: ThemeChoice; label: string; icon: IconName }[] = [
  { value: 'light', label: 'Light theme', icon: 'sun' },
  { value: 'dark', label: 'Dark theme', icon: 'moon' },
  { value: 'system', label: 'Use device theme', icon: 'monitor' },
]

export function ThemeSwitch({ className }: { className?: string }) {
  const theme = useTheme()
  const index = OPTIONS.findIndex((o) => o.value === theme)
  const current = OPTIONS[index]
  const next = OPTIONS[(index + 1) % OPTIONS.length]
  return (
    <div className={['theme-switch', className].filter(Boolean).join(' ')}>
      {/* Wide screens: all three choices at once. */}
      <div className="theme-switch__group" role="group" aria-label="Theme">
        {OPTIONS.map((o) => (
          <button
            key={o.value}
            type="button"
            className="theme-switch__option"
            aria-pressed={theme === o.value}
            aria-label={o.label}
            title={o.label}
            onClick={() => setTheme(o.value)}
          >
            <Icon name={o.icon} size={15} />
          </button>
        ))}
      </div>
      {/* Narrow screens: one button that moves to the next choice. */}
      <button
        type="button"
        className="theme-switch__cycle"
        aria-label={`Theme: ${current.label.toLowerCase()}. Switch to ${next.label.toLowerCase()}`}
        title={`Switch to ${next.label.toLowerCase()}`}
        onClick={() => setTheme(next.value)}
      >
        <Icon name={current.icon} size={16} />
      </button>
    </div>
  )
}
