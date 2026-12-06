import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import { CheckCircle2, CircleAlert, Info, X } from 'lucide-react'

const ToastContext = createContext(() => {})
let nextId = 0

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([])
  const dismiss = useCallback((id) => setToasts((items) => items.filter((item) => item.id !== id)), [])
  const notify = useCallback((message, type = 'success', duration = 4500) => {
    const id = ++nextId
    setToasts((items) => [...items.slice(-2), { id, message, type }])
    if (duration) setTimeout(() => dismiss(id), duration)
  }, [dismiss])
  const value = useMemo(() => notify, [notify])
  return <ToastContext.Provider value={value}>
    {children}
    <div className="toast-stack" aria-live="polite">
      {toasts.map((toast) => <div className={`toast toast-${toast.type}`} key={toast.id}>
        {toast.type === 'success' ? <CheckCircle2 /> : toast.type === 'error' ? <CircleAlert /> : <Info />}
        <span>{toast.message}</span><button onClick={() => dismiss(toast.id)} aria-label="Dismiss"><X /></button>
      </div>)}
    </div>
  </ToastContext.Provider>
}

export const useToast = () => useContext(ToastContext)
