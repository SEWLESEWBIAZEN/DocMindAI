/**
 * What floats on the sign-in and sign-up pages and beside the hero, besides the AI sparkles: the things
 * DocuMind works with. Each carries a question, not a claim; clicking one opens the agent
 * with that question ready to send, so the answer comes from the product guide with sources.
 */
import type { IconName } from '../../../components/ui'

export type FloatingTopic =
  | { kind: 'file'; type: 'pdf' | 'docx' | 'txt' | 'md'; label: string; question: string }
  | { kind: 'icon'; icon: IconName; question: string }

export const FLOATING_TOPICS: FloatingTopic[] = [
  { kind: 'file', type: 'pdf', label: 'PDF', question: 'How does DocuMind work with PDF files?' },
  { kind: 'file', type: 'docx', label: 'DOCX', question: 'Can I upload Word documents to DocuMind?' },
  { kind: 'file', type: 'md', label: 'MD', question: 'Which file types does DocuMind support?' },
  { kind: 'file', type: 'txt', label: 'TXT', question: 'Can I upload plain text files to DocuMind?' },
  { kind: 'icon', icon: 'search', question: 'How does DocuMind find answers in my documents?' },
  { kind: 'icon', icon: 'quote', question: 'How does DocuMind show where an answer came from?' },
  { kind: 'icon', icon: 'signature', question: 'Can I sign documents with DocuMind?' },
  { kind: 'icon', icon: 'shield', question: 'How does DocuMind keep my documents private?' },
  { kind: 'icon', icon: 'users', question: 'Can my team work together in DocuMind?' },
  { kind: 'icon', icon: 'mic', question: 'Can I ask DocuMind questions by voice?' },
  { kind: 'icon', icon: 'layers', question: 'What are workspaces in DocuMind?' },
  { kind: 'icon', icon: 'chart', question: 'How much does DocuMind cost?' },
]

/** A link to the agent on the landing page with the question filled in (never sent). */
export function askHref(question?: string): string {
  return question ? `/?ask=${encodeURIComponent(question)}#ask` : '/#ask'
}
