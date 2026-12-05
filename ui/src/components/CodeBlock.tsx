/** Line-numbered, read-only code. Plain text: no highlighting library, nothing decorative. */
export function CodeBlock({
  text,
  firstLine = 1,
  highlight,
  label,
}: {
  text: string;
  /** Number shown beside the first line. */
  firstLine?: number;
  /** Inclusive range of line numbers to mark. */
  highlight?: readonly [number, number];
  label: string;
}) {
  const lines = text.replace(/\n+$/, '').split('\n');
  return (
    <pre className="code" role="region" aria-label={label} tabIndex={0}>
      {lines.map((line, i) => {
        const n = firstLine + i;
        const hl = highlight !== undefined && n >= highlight[0] && n <= highlight[1];
        return (
          <span key={n} className={hl ? 'line hl' : 'line'}>
            <span className="ln">{n}</span>
            <span className="src">{line === '' ? ' ' : line}</span>
            {'\n'}
          </span>
        );
      })}
    </pre>
  );
}
