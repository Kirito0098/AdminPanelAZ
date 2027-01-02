import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import type { ConfirmDialogProps } from '@/components/shared/ConfirmDialog'

type ConfirmOptions = Omit<ConfirmDialogProps, 'open' | 'onOpenChange' | 'onConfirm'> & {
  onConfirm: () => void | Promise<void>
}

const defaultState: ConfirmOptions | null = null

export function useConfirmDialog(scope?: string | number | null) {
  const [options, setOptions] = useState<ConfirmOptions | null>(defaultState)
  const running = useRef(false)
  const [loading, setLoading] = useState(false)

  // A confirmation belongs to the target and permissions shown when it opened.
  useLayoutEffect(() => {
    setOptions(null)
  }, [scope])

  const confirm = useCallback((opts: ConfirmOptions) => {
    setOptions(opts)
    setLoading(false)
  }, [])

  const close = useCallback(() => {
    if (loading) return
    setOptions(null)
  }, [loading])

  const handleConfirm = useCallback(async () => {
    if (!options || running.current) return
    running.current = true
    setLoading(true)
    try {
      await options.onConfirm()
      setOptions((current) => current === options ? null : current)
    } finally {
      running.current = false
      setLoading(false)
    }
  }, [options])

  const dialogProps: ConfirmDialogProps | null = options
    ? {
        ...options,
        open: true,
        onOpenChange: (open) => !open && close(),
        loading,
        onConfirm: handleConfirm,
      }
    : null

  return { confirm, close, dialogProps, isOpen: options !== null }
}

