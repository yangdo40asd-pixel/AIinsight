import React from 'react';

interface FormattedTextProps {
  text?: string;
  className?: string;
  compact?: boolean;
}

/**
 * Strips raw AI markdown tokens (**, __, ###, `, etc.) so they never appear as literal symbols in UI.
 */
export function cleanMarkdownArtifacts(input: string): string {
  if (!input) return '';
  return input
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*\*/g, '')
    .replace(/__([^_]+)__/g, '$1')
    .replace(/__/g, '')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*[\*\-]\s+/gm, '• ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

interface ParsedLine {
  type: 'paragraph' | 'bullet';
  badge?: string;
  content: string;
}

function parseStructuredLines(rawText: string): ParsedLine[] {
  const cleaned = cleanMarkdownArtifacts(rawText);
  if (!cleaned) return [];

  const rawLines = cleaned
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);

  // If the AI returned a single long wall of text (3+ sentences, > 160 chars) with no line breaks,
  // split the first sentence as the core conclusion and turn subsequent sentences into readable points.
  if (rawLines.length === 1 && rawLines[0].length > 160) {
    const sentences = rawLines[0]
      .split(/(?<=[.?!다요음함])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);

    if (sentences.length >= 3) {
      const lead = sentences[0];
      const rest = sentences.slice(1);
      return [
        { type: 'paragraph', content: lead },
        ...rest.map((s) => {
          const yearMatch = s.match(/^(20\d{2}년(?:에는|은|도)?)\s*(.+)$/);
          if (yearMatch) {
            return {
              type: 'bullet' as const,
              badge: yearMatch[1].replace(/(에는|은|도)$/, ''),
              content: yearMatch[2],
            };
          }
          return { type: 'bullet' as const, content: s };
        }),
      ];
    }
  }

  const result: ParsedLine[] = [];

  for (const line of rawLines) {
    const bulletMatch = line.match(/^(?:[•‧▪▸\-*]|[①②③④⑤]|\d+[.)])\s*(.+)$/);
    if (bulletMatch) {
      const body = bulletMatch[1].trim();
      const colonIdx = body.indexOf(':');
      if (colonIdx > 0 && colonIdx <= 20) {
        const badge = body.slice(0, colonIdx).trim();
        const content = body.slice(colonIdx + 1).trim();
        if (content) {
          result.push({ type: 'bullet', badge, content });
          continue;
        }
      }
      result.push({ type: 'bullet', content: body });
    } else {
      // Also check if a plain line starts with "[키워드] 설명" or "키워드: 설명" when there are multiple lines
      const colonIdx = line.indexOf(':');
      if (rawLines.length > 1 && colonIdx > 0 && colonIdx <= 16 && !line.startsWith('기준') && !line.startsWith('출처')) {
        const badge = line.slice(0, colonIdx).trim();
        const content = line.slice(colonIdx + 1).trim();
        if (content) {
          result.push({ type: 'bullet', badge, content });
          continue;
        }
      }
      result.push({ type: 'paragraph', content: line });
    }
  }

  return result;
}

export const FormattedText: React.FC<FormattedTextProps> = ({
  text,
  className = '',
  compact = false,
}) => {
  if (!text) return null;

  const parsed = parseStructuredLines(text);
  if (parsed.length === 0) return null;

  const paragraphs = parsed.filter((p) => p.type === 'paragraph');
  const bullets = parsed.filter((p) => p.type === 'bullet');

  // Simple single paragraph
  if (bullets.length === 0 && paragraphs.length === 1) {
    return (
      <p className={`text-xs sm:text-sm text-slate-700 leading-relaxed ${className}`}>
        {paragraphs[0].content}
      </p>
    );
  }

  return (
    <div className={`space-y-2.5 ${className}`}>
      {parsed.map((item, idx) => {
        if (item.type === 'paragraph') {
          const isFirstLead = idx === 0 && bullets.length > 0;
          return (
            <p
              key={idx}
              className={`leading-relaxed ${
                isFirstLead
                  ? 'text-xs sm:text-sm font-semibold text-slate-900'
                  : 'text-xs sm:text-sm text-slate-700'
              }`}
            >
              {item.content}
            </p>
          );
        }

        return (
          <div
            key={idx}
            className={`flex items-start gap-2.5 ${
              compact
                ? 'py-1'
                : 'p-2.5 sm:px-3.5 sm:py-2.5 bg-slate-50/90 border border-slate-100 rounded-xl'
            }`}
          >
            {item.badge ? (
              <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-bold bg-[#e5f6f5] text-[#007a82] shrink-0 mt-0.5">
                {item.badge}
              </span>
            ) : (
              <span className="w-1.5 h-1.5 rounded-full bg-[#008e96] shrink-0 mt-2" />
            )}
            <span className="text-xs sm:text-sm text-slate-700 leading-relaxed flex-1">
              {item.content}
            </span>
          </div>
        );
      })}
    </div>
  );
};
