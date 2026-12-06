import type { ReactNode } from 'react'
import { Button, type ButtonProps } from '@/components/ui/button'
import { cn } from '@/lib/utils'

interface ToolbarButtonProps {
  icon: ReactNode
  label: string
  shortLabel?: string
  onClick?: () => void
  disabled?: boolean
  variant?: ButtonProps['variant']
  size?: ButtonProps['size']
  className?: string
}

export default function ToolbarButton({
  icon,
  label,
  shortLabel,
  onClick,
  disabled,
  variant = 'outline',
  size,
  className,
}: ToolbarButtonProps) {
  const showIconOnly = !shortLabel

  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      className={cn('gap-2 touch-manipulation', showIconOnly && 'max-md:min-h-[44px] max-md:min-w-[44px]', className)}
      onClick={onClick}
      disabled={disabled}
      aria-label={showIconOnly ? label : undefined}
    >
      {icon}
      {shortLabel ? (
        <>
          <span className="sm:hidden">{shortLabel}</span>
          <span className="hidden sm:inline">{label}</span>
        </>
      ) : (
        <span className="hidden sm:inline">{label}</span>
      )}
    </Button>
  )
}
