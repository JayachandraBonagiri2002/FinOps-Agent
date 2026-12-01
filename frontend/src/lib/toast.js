/**
 * Toast context lives in its own module so component files can export only
 * components (react-refresh constraint). The provider is in components/ui.jsx.
 */
import { createContext, useContext } from 'react'

export const ToastContext = createContext(null)

/** const toast = useToast(); toast('success', 'Title', 'optional message') */
export function useToast() {
  const push = useContext(ToastContext)
  return push || (() => {})
}
