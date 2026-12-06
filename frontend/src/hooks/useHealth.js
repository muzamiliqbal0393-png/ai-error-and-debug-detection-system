import { useEffect, useState } from 'react'
import { api } from '../services/api'

/**
 * Single source of truth for backend health.
 * Returns the real engine reported by the API (PostgreSQL, SQLite, ...)
 * so the UI never claims a database it is not actually using.
 */
export function useHealth() {
  const [health, setHealth] = useState(null)
  useEffect(() => {
    let active = true
    const check = () => api.health().then((data) => { if (active) setHealth(data) }).catch(() => { if (active) setHealth({ status: 'offline' }) })
    check()
    const timer = setInterval(check, 30000)
    return () => { active = false; clearInterval(timer) }
  }, [])
  const engine = health?.database_engine || (health ? 'Database' : '…')
  return { health, engine }
}
