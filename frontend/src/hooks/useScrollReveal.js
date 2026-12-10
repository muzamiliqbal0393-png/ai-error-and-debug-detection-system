import { useEffect } from 'react'

/**
 * Observe `.scroll-reveal` elements (including those mounted after async data fetches)
 * and mark them `data-revealed="true"` as they enter the viewport.
 */
export function useScrollReveal(key = '', selector = '.scroll-reveal') {
  useEffect(() => {
    if (typeof window === 'undefined' || typeof document === 'undefined') return undefined

    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    const hasIO = typeof window.IntersectionObserver === 'function'

    let observer = null
    if (!reduced && hasIO) {
      observer = new window.IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              entry.target.dataset.revealed = 'true'
              observer.unobserve(entry.target)
            }
          })
        },
        { threshold: 0.06, rootMargin: '0px 0px -24px 0px' },
      )
    }

    const bindNodes = () => {
      const nodes = Array.from(document.querySelectorAll(selector))
      nodes.forEach((node, index) => {
        if (node.dataset.revealBound) return
        node.dataset.revealBound = 'true'
        if (reduced || !observer) {
          node.dataset.revealed = 'true'
          return
        }
        node.style.setProperty('--reveal-delay', `${Math.min(index % 4, 3) * 65}ms`)
        const rect = node.getBoundingClientRect()
        if (rect.top < window.innerHeight + 60) {
          requestAnimationFrame(() => { node.dataset.revealed = 'true' })
        } else {
          observer.observe(node)
        }
      })
    }

    bindNodes()
    const mo = typeof window.MutationObserver === 'function'
      ? new window.MutationObserver(() => bindNodes())
      : null
    mo?.observe(document.body, { childList: true, subtree: true })

    return () => {
      mo?.disconnect()
      observer?.disconnect()
    }
  }, [key, selector])
}
