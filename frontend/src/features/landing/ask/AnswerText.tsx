/**
 * A small renderer for a visitor answer: paragraphs, bullet lists, **bold** and [n]
 * citation markers. Everything becomes React text nodes (no HTML is ever parsed), and
 * it keeps the landing bundle free of a Markdown library.
 */
import { Icon } from '../components/Icon'
import { inline, toBlocks } from './blocks'

export function AnswerText({
  text,
  cited,
  active,
  onCite,
}: {
  text: string
  cited: ReadonlySet<number>
  active: number | null
  onCite: (n: number) => void
}) {
  return (
    <div className="lp-ask__answer">
      {toBlocks(text).map((block, i) => {
        if (block.kind === 'list') {
          return (
            <ul key={i}>
              {block.items.map((item, j) => (
                <li key={j}>{inline(item, cited, active, onCite)}</li>
              ))}
            </ul>
          )
        }
        if (block.kind === 'note') {
          return (
            <p key={i} className="lp-ask__note">
              <Icon name="info" size={15} />
              <span>
                <strong>Good to know: </strong>
                {inline(block.text, cited, active, onCite)}
              </span>
            </p>
          )
        }
        return <p key={i}>{inline(block.text, cited, active, onCite)}</p>
      })}
    </div>
  )
}
