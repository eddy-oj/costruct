import './SourceCodeLink.css'

// Public source repository. Costruct is source-available under the Business
// Source License 1.1; each release becomes AGPL-3.0-or-later after four years.
export const SOURCE_REPOSITORY_URL = 'https://github.com/eddy-oj/costruct'
// The public repository is live. Set this to false to show "Coming soon" in
// place of every source link, for example if the repository is taken down.
export const SOURCE_REPOSITORY_PUBLIC = true

/** GitHub's mark (Octicons mark-github, MIT licence). */
export function GitHubMark({ size = 16 }: { size?: number }) {
  return <svg className="github-mark" aria-hidden="true" focusable="false" viewBox="0 0 16 16" width={size} height={size}>
    <path fill="currentColor" d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z" />
  </svg>
}

/** Navigation item for the public source code, with a visible "source available" cue. */
export function SourceCodeLink({ className = '', compact = false }: { className?: string; compact?: boolean }) {
  const classes = `source-code-link${compact ? ' source-code-link--compact' : ''}${className ? ` ${className}` : ''}`
  if (!SOURCE_REPOSITORY_PUBLIC) {
    return <span className={`${classes} source-code-link--soon`} role="note" aria-label="Source code on GitHub, coming soon" title="Source code on GitHub: coming soon">
      <GitHubMark />
      <span className="source-code-link__label">Source available</span>
      <span className="source-code-link__soon"><span className="source-code-link__soon-lead">Coming </span>soon</span>
    </span>
  }
  return <a
    className={classes}
    href={SOURCE_REPOSITORY_URL}
    target="_blank"
    rel="noreferrer"
    aria-label="Source code on GitHub (source available, opens in a new tab)"
    title="Source available on GitHub"
  >
    <GitHubMark />
    <span className="source-code-link__label">Source available</span>
  </a>
}

/** Inline text link to the source, or a "coming soon" note while it is private. */
export function SourceCodeText({ children, className, onClick }: { children: string; className?: string; onClick?: () => void }) {
  if (!SOURCE_REPOSITORY_PUBLIC) {
    return <span className={className ? `${className} source-code-text--soon` : 'source-code-text--soon'}>{children} <span className="source-code-link__soon">Coming soon</span></span>
  }
  return <a className={className} href={SOURCE_REPOSITORY_URL} target="_blank" rel="noreferrer" onClick={onClick}>{children}</a>
}
