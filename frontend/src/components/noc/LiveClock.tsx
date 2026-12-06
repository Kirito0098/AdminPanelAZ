import { useEffect, useState } from 'react'
import { formatTime } from '@/lib/datetime'

export default function LiveClock() {
  const [time, setTime] = useState('')

  useEffect(() => {
    const tick = () => setTime(formatTime(new Date()))
    tick()
    const id = setInterval(tick, 1000)
    return () => clearInterval(id)
  }, [])

  return <span className="mono text-xs text-muted-foreground">{time}</span>
}
