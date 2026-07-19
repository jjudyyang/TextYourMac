import React, { useState } from "react"
import { CircleStop, GripVertical, SendHorizontal, SquareTerminal } from "lucide-react"

interface QueueCommandsProps {
  chatInput: string
  onChatInputChange: (value: string) => void
  onChatSubmit: () => void
  chatLoading: boolean
  agentStatus: string | null
  isAgentRunning: boolean
  onPauseAgent: () => void
  isChatOpen: boolean
  onTogglePopup: () => void
}

const QueueCommands: React.FC<QueueCommandsProps> = ({
  chatInput,
  onChatInputChange,
  onChatSubmit,
  chatLoading,
  agentStatus,
  isAgentRunning,
  onPauseAgent,
  isChatOpen,
  onTogglePopup
}) => {
  const [isInputActive, setIsInputActive] = useState(false)
  const [isGlowing, setIsGlowing] = useState(false)
  const [showPersistentGlow, setShowPersistentGlow] = useState(false)
  const formRef = React.useRef<HTMLFormElement>(null)

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (chatInput.trim() && !chatLoading) {
      // Trigger glow animation when submitting
      setIsGlowing(true)
      setTimeout(() => {
        setIsGlowing(false)
        setShowPersistentGlow(true)
      }, 1500)

      onChatSubmit()
      setIsInputActive(false)
    }
  }

  const handleBarClick = () => {
    if (isAgentRunning) {
      onTogglePopup()
    } else {
      if (!isInputActive) {
        setIsInputActive(true)
      }
    }
  }

  // Trigger glow animation when agent starts running (for iMessage)
  // and remove persistent glow when agent stops
  React.useEffect(() => {
    if (isAgentRunning) {
      // Agent just started - trigger the animation
      setIsGlowing(true)
      const timeout = setTimeout(() => {
        setIsGlowing(false)
        setShowPersistentGlow(true)
      }, 1500)
      return () => clearTimeout(timeout)
    } else {
      // Agent stopped - remove persistent glow
      setShowPersistentGlow(false)
    }
  }, [isAgentRunning])

  // Track mouse position to enable/disable click-through
  React.useEffect(() => {
    let rafId: number | null = null

    const handleMouseMove = (e: MouseEvent) => {
      if (rafId) return // Debounce using requestAnimationFrame

      rafId = requestAnimationFrame(() => {
        if (formRef.current) {
          const rect = formRef.current.getBoundingClientRect()
          const isOverBar =
            e.clientX >= rect.left &&
            e.clientX <= rect.right &&
            e.clientY >= rect.top &&
            e.clientY <= rect.bottom

          window.electronAPI?.setWindowClickThrough(!isOverBar)
        }
        rafId = null
      })
    }

    document.addEventListener('mousemove', handleMouseMove)

    // Enable click-through initially
    window.electronAPI?.setWindowClickThrough(true)

    return () => {
      document.removeEventListener('mousemove', handleMouseMove)
      if (rafId) cancelAnimationFrame(rafId)
    }
  }, [])

  return (
    <div className="crt-shell w-full max-w-3xl min-w-[520px] mx-auto py-1">
      <form
        ref={formRef}
        onSubmit={handleSubmit}
        className={`crt-command-bar draggable-area flex items-center gap-2 px-2 ${isGlowing ? 'crt-booting' : ''} ${showPersistentGlow ? 'crt-live' : ''}`}
        aria-expanded={isChatOpen}
      >
        <div className="flex shrink-0 items-center gap-2 px-2 text-[#9cffb6]/80">
          <SquareTerminal size={15} aria-hidden="true" />
          <span className="hidden sm:inline text-[17px] leading-none">text ur mac</span>
        </div>

        {isInputActive && !isAgentRunning ? (
          <div className="flex min-w-0 flex-1 items-center gap-2" style={{ WebkitAppRegion: 'no-drag' } as React.CSSProperties}>
            <span className="shrink-0 text-[17px] text-[#d9ffd6]/70">human@mac &gt;</span>
            <input
              type="text"
              value={chatInput}
              onChange={(e) => onChatInputChange(e.target.value)}
              placeholder="ask the computer what to do..."
              disabled={chatLoading}
              autoFocus
              onBlur={() => !chatInput && setIsInputActive(false)}
              className="crt-command-input min-w-0 flex-1 bg-transparent text-[18px] text-[#65ff91] placeholder-[#65ff91]/45 focus:outline-none disabled:opacity-50"
            />
            <button
              className="crt-icon-button"
              title="Send"
              type="submit"
              disabled={!chatInput.trim() || chatLoading}
            >
              <SendHorizontal size={15} aria-hidden="true" />
            </button>
          </div>
        ) : (
          <div
            onClick={handleBarClick}
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-[4px] px-2 py-1 transition-colors hover:bg-[#65ff91]/10"
            style={{ WebkitAppRegion: 'no-drag' } as React.CSSProperties}
          >
            {agentStatus ? (
              <>
                <span className="crt-live-dot" aria-hidden="true" />
                <span className="shrink-0 text-[17px] text-[#d9ffd6]/70">computer &gt;</span>
                <span className="min-w-0 truncate text-[18px] text-[#65ff91]">
                  {agentStatus}
                </span>
              </>
            ) : (
              <>
                <span className="crt-live-dot crt-live-dot-idle" aria-hidden="true" />
                <span className="shrink-0 text-[17px] text-[#d9ffd6]/70">human@mac &gt;</span>
                <span className="min-w-0 truncate text-[18px] text-[#65ff91]/70">
                  computer online
                </span>
              </>
            )}
          </div>
        )}

        {isAgentRunning && (
          <button
            onClick={onPauseAgent}
            className="crt-icon-button crt-stop-button"
            style={{ WebkitAppRegion: 'no-drag' } as React.CSSProperties}
            title="Stop Agent"
            type="button"
          >
            <CircleStop size={15} aria-hidden="true" />
          </button>
        )}

        <div
          className="flex cursor-move items-center px-1 text-[#65ff91]/40 transition-colors hover:text-[#65ff91]/70"
          title="Drag to move"
        >
          <GripVertical size={16} aria-hidden="true" />
        </div>
      </form>
    </div>
  )
}

export default QueueCommands
