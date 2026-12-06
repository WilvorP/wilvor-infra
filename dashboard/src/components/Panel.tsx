import type { ReactNode } from 'react';

import styles from './Panel.module.css';

export interface PanelProps {
  title: string;
  /** Short qualifier rendered next to the title, e.g. a count. */
  meta?: ReactNode;
  /** Controls rendered on the right of the panel header. */
  actions?: ReactNode;
  children: ReactNode;
  /** Removes body padding for panels whose content manages its own layout. */
  flush?: boolean;
  /**
   * `fill` keeps the panel inside a fixed parent and scrolls its body.
   * `document` lets the panel grow with its content so the page scrolls.
   */
  layout?: 'fill' | 'document';
  className?: string;
}

/** Bordered surface with a dense header. The primary content container. */
export function Panel({
  title,
  meta,
  actions,
  children,
  flush = false,
  layout = 'fill',
  className,
}: PanelProps) {
  const documentLayout = layout === 'document';
  const bodyClass = documentLayout
    ? flush
      ? styles.bodyFlushDocument
      : styles.bodyDocument
    : flush
      ? styles.bodyFlush
      : styles.body;

  return (
    <section
      className={[styles.panel, documentLayout ? styles.panelDocument : '', className]
        .filter(Boolean)
        .join(' ')}
      aria-label={title}
    >
      <header className={styles.header}>
        <h2 className={styles.title}>{title}</h2>
        {meta ? <span className={styles.meta}>{meta}</span> : null}
        {actions ? <div className={styles.actions}>{actions}</div> : null}
      </header>
      <div className={bodyClass}>{children}</div>
    </section>
  );
}
