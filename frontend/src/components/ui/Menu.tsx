import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

import { Icon, type IconName } from './Icon'

export interface MenuItem {
  label: string
  icon?: IconName
  onSelect: () => void
  danger?: boolean
  disabled?: boolean
  /** Set for one-of-several choices: the item becomes a menuitemradio. */
  checked?: boolean
}

interface MenuProps {
  /** Accessible label for the trigger. */
  label: string
  trigger: ReactNode
  /** `{ group }` is a small visual heading; give the items themselves self-explanatory labels. */
  items: (MenuItem | 'separator' | { group: string })[]
  align?: 'start' | 'end'
  header?: ReactNode
  className?: string
  triggerClassName?: string
}

const GAP = 6
const MIN_WIDTH = 220
const VIEWPORT_PAD = 8

function placePopover(
  trigger: DOMRect,
  popover: { width: number; height: number },
  align: 'start' | 'end',
): { top: number; left: number } {
  const below = trigger.bottom + GAP
  const above = trigger.top - GAP - popover.height
  const fitsBelow = below + popover.height <= window.innerHeight - VIEWPORT_PAD
  const fitsAbove = above >= VIEWPORT_PAD
  const top = !fitsBelow && fitsAbove ? above : Math.min(below, window.innerHeight - VIEWPORT_PAD - popover.height)

  let left = align === 'end' ? trigger.right - popover.width : trigger.left
  left = Math.min(Math.max(VIEWPORT_PAD, left), window.innerWidth - VIEWPORT_PAD - popover.width)
  return { top: Math.max(VIEWPORT_PAD, top), left }
}

function applyPopoverStyle(
  triggerEl: HTMLElement,
  menuEl: HTMLElement,
  align: 'start' | 'end',
  matchTriggerWidth: boolean,
): void {
  const triggerRect = triggerEl.getBoundingClientRect()
  // Workspace switcher: match the trigger when the sidebar is wide; use 260px when
  // collapsed to an icon rail (same as the previous CSS rule).
  const matchedWidth = matchTriggerWidth
    ? triggerRect.width < 120
      ? 260
      : triggerRect.width
    : Math.max(MIN_WIDTH, menuEl.offsetWidth)
  const placed = placePopover(triggerRect, { width: matchedWidth, height: menuEl.offsetHeight }, align)
  menuEl.style.top = `${placed.top}px`
  menuEl.style.left = `${placed.left}px`
  menuEl.style.minWidth = `${matchTriggerWidth ? matchedWidth : MIN_WIDTH}px`
  if (matchTriggerWidth) menuEl.style.width = `${matchedWidth}px`
  else menuEl.style.removeProperty('width')
  menuEl.style.visibility = 'visible'
}

/** Menu button (WAI-ARIA pattern): arrows, Home/End, Escape, type-ahead free.
 *  The popover is portaled to ``document.body`` so overflow parents (e.g. Documents
 *  ``.table-wrap``) cannot clip it. */
export function Menu({ label, trigger, items, align = 'end', header, className, triggerClassName }: MenuProps) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const button = useRef<HTMLButtonElement>(null)
  const popover = useRef<HTMLDivElement>(null)
  const matchTriggerWidth = Boolean(className?.split(/\s+/).includes('ws-switcher'))
  const actionable = items.filter((item): item is MenuItem => typeof item === 'object' && 'onSelect' in item && !item.disabled)

  const focusItem = (index: number) => {
    const nodes = popover.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not([disabled])')
    if (!nodes?.length) return
    nodes[(index + nodes.length) % nodes.length]?.focus()
  }

  useLayoutEffect(() => {
    if (!open) return
    if (button.current && popover.current) {
      applyPopoverStyle(button.current, popover.current, align, matchTriggerWidth)
    }
    requestAnimationFrame(() => focusItem(0))
  }, [open, align, matchTriggerWidth])

  useEffect(() => {
    if (!open) return
    const onDown = (event: MouseEvent) => {
      const target = event.target as Node
      if (button.current?.contains(target) || popover.current?.contains(target)) return
      setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        button.current?.focus()
      }
    }
    const onReposition = () => {
      if (button.current && popover.current) {
        applyPopoverStyle(button.current, popover.current, align, matchTriggerWidth)
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('resize', onReposition)
    // Capture scrolls from overflow ancestors (table-wrap, sidebar, …).
    window.addEventListener('scroll', onReposition, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onReposition)
      window.removeEventListener('scroll', onReposition, true)
    }
  }, [open, align, matchTriggerWidth])

  const close = (refocus = true) => {
    setOpen(false)
    if (refocus) button.current?.focus()
  }

  const onKeyDown = (event: React.KeyboardEvent) => {
    const nodes = Array.from(popover.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not([disabled])') ?? [])
    const current = nodes.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      focusItem(current + 1)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      focusItem(current - 1)
    } else if (event.key === 'Home') {
      event.preventDefault()
      focusItem(0)
    } else if (event.key === 'End') {
      event.preventDefault()
      focusItem(nodes.length - 1)
    } else if (event.key === 'Tab') {
      close(false)
    }
  }

  const menu = open ? (
    <div
      ref={popover}
      className={`menu__popover menu__popover--portal menu__popover--${align}${matchTriggerWidth ? ' menu__popover--match-trigger' : ''}`}
      id={id}
      role="menu"
      aria-label={label}
      style={{ visibility: 'hidden' }}
      onKeyDown={onKeyDown}
    >
      {header && <div className="menu__header">{header}</div>}
      {items.map((item, index) =>
        item === 'separator' ? (
          <div key={`sep-${index}`} className="menu__separator" role="separator" />
        ) : typeof item === 'object' && 'group' in item ? (
          <div key={`group-${item.group}`} className="menu__group" aria-hidden="true">
            {item.group}
          </div>
        ) : (
          <button
            key={item.label}
            type="button"
            role={item.checked === undefined ? 'menuitem' : 'menuitemradio'}
            aria-checked={item.checked}
            className={`menu__item${item.danger ? ' menu__item--danger' : ''}`}
            disabled={item.disabled}
            tabIndex={-1}
            onClick={() => {
              close()
              item.onSelect()
            }}
          >
            {item.icon && <Icon name={item.icon} size={16} />}
            {item.label}
            {item.checked && <Icon name="check" size={16} className="menu__check" />}
          </button>
        ),
      )}
      {actionable.length === 0 && <div className="menu__empty">No actions</div>}
    </div>
  ) : null

  return (
    <div className={`menu ${className ?? ''}`}>
      <button
        ref={button}
        type="button"
        className={triggerClassName ?? 'btn btn--ghost btn--md'}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={label}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' && !open) {
            event.preventDefault()
            setOpen(true)
          }
        }}
      >
        {trigger}
      </button>
      {menu && createPortal(menu, document.body)}
    </div>
  )
}
