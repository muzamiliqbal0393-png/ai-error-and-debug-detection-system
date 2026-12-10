import { useEffect } from 'react'

/**
 * Observe elements matching `selector` (or `.scroll-reveal`) inside a root container
 * and mark them `data-revealed="true"` as they enter the viewport for 3D side reveals.
 */
export function useScrollReveal(key = '', selector = '.scroll-reveal') {
  useEffect(() => {
    const nodes = Array.from(document.querySelectorAll(selector))
    if (!nodes.length) return undefined

    if (
      typeof window === 'undefined' ||
      typeof window.IntersectionObserver !== 'function' ||
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    ) {
      nodes.forEach((node) => { node.dataset.revealed = 'true' })
      return undefined
    }

    const observer = new window.IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.dataset.revealed = 'true'
            observer.unobserve(entry.target)
          }
        })
      },
      { threshold: 0.08, rootMargin: '0px 0px -36px 0px' },
    )

    nodes.forEach((node, index) => {
      node.style.setProperty('--reveal-delay', `${Math.min(index % 4, 3) * 70}ms`)
      observer.observe(node)
    })

    // Ensure anything above or near the initial viewport reveals smoothly even on fast load
    const safety = setTimeout(() => {
      nodes.forEach((node) => {
        const rect = node.getBoundingClientRect()
        if (rect.top < window.innerHeight + 60) {
          node.dataset.revealed = 'true'
        }
      })
    }, 180)

    return () => {
      clearTimeout(safety)
      observer.disconnect()
    }
  }, [key, selector])
}
