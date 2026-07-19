import React, { useState, useEffect, useRef } from "react"
import { useQuery } from "react-query"
import {
  Toast,
  ToastTitle,
  ToastDescription,
  ToastVariant,
  ToastMessage
} from "../components/ui/toast"
import QueueCommands from "../components/Queue/QueueCommands"
import { SquareTerminal, X } from "lucide-react"

interface QueueProps {
  setView: React.Dispatch<React.SetStateAction<"queue" | "solutions" | "debug">>
}

type TerminalRole = "human" | "computer" | "system" | "error"

interface TerminalLine {
  role: TerminalRole
  text: string
  time: string
}

const terminalTime = () =>
  new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  }).format(new Date())

const createTerminalLine = (role: TerminalRole, text: string): TerminalLine => ({
  role,
  text,
  time: terminalTime()
})

const terminalRoleLabel: Record<TerminalRole, string> = {
  human: "human@mac",
  computer: "computer",
  system: "system",
  error: "error"
}

const terminalRoleClassName: Record<TerminalRole, string> = {
  human: "text-[#dfffd7]",
  computer: "text-[#65ff91]",
  system: "text-[#b9ffc9]/75",
  error: "text-[#ff8a8a]"
}

const Queue: React.FC<QueueProps> = ({ setView }) => {
  const [toastOpen, setToastOpen] = useState(false)
  const [toastMessage, setToastMessage] = useState<ToastMessage>({
    title: "",
    description: "",
    variant: "neutral"
  })

  const contentRef = useRef<HTMLDivElement>(null)

  const [chatInput, setChatInput] = useState("")
  const [terminalHistory, setTerminalHistory] = useState<TerminalLine[]>([])
  const [chatLoading, setChatLoading] = useState(false)
  const [isChatOpen, setIsChatOpen] = useState(false)
  const chatMessagesEndRef = useRef<HTMLDivElement>(null)
  const [agentStatus, setAgentStatus] = useState<string | null>(null)
  const [isAgentRunning, setIsAgentRunning] = useState(false)

  const agentTimeoutsRef = useRef<NodeJS.Timeout[]>([])
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  const { data: screenshots = [], refetch } = useQuery<Array<{ path: string; preview: string }>, Error>(
    ["screenshots"],
    async () => {
      try {
        const existing = await window.electronAPI.getScreenshots()
        return existing
      } catch (error) {
        console.error("Error loading screenshots:", error)
        showToast("Error", "Failed to load existing screenshots", "error")
        return []
      }
    },
    {
      staleTime: Infinity,
      cacheTime: Infinity,
      refetchOnWindowFocus: true,
      refetchOnMount: true
    }
  )

  const showToast = (
    title: string,
    description: string,
    variant: ToastVariant
  ) => {
    setToastMessage({ title, description, variant })
    setToastOpen(true)
  }

  const handleDeleteScreenshot = async (index: number) => {
    const screenshotToDelete = screenshots[index]

    try {
      const response = await window.electronAPI.deleteScreenshot(
        screenshotToDelete.path
      )

      if (response.success) {
        refetch()
      } else {
        console.error("Failed to delete screenshot:", response.error)
        showToast("Error", "Failed to delete the screenshot file", "error")
      }
    } catch (error) {
      console.error("Error deleting screenshot:", error)
    }
  }

  const handleTogglePopup = () => {
    setIsChatOpen(!isChatOpen)
  }

  const handleChatSubmit = async () => {
    if (!chatInput.trim()) return

    const userMessage = chatInput.trim()
    setChatInput("")

    // Stop any existing agent thread first to prevent "active thread" errors
    try {
      await window.electronAPI.stopAgent()
    } catch (err) {
      console.log('No active agent to stop, continuing...')
    }

    setTerminalHistory([
      createTerminalLine("human", userMessage),
      createTerminalLine(
        "computer",
        "got it. i'm checking the mac and thinking out loud."
      )
    ])

    // Clear previous timeouts
    agentTimeoutsRef.current.forEach(clearTimeout)
    agentTimeoutsRef.current = []

    // Now start the new agent request
    setChatLoading(true)
    setIsAgentRunning(true)
    setIsChatOpen(true)
    setAgentStatus("thinking out loud...")

    // Send message to Agent S via POST /api/chat
    // The actual status updates will come from POST /api/currentaction
    try {
      const response = await window.electronAPI.sendChatPrompt(userMessage)
      console.log("Chat message forwarded through server:", response)
    } catch (err) {
      console.error('Error sending chat message:', err)
      setAgentStatus(null)
      setChatLoading(false)
      setIsAgentRunning(false)
      setTerminalHistory((history) => [
        ...history,
        createTerminalLine("error", `could not send prompt: ${String(err)}`)
      ].slice(-80))
    }
  }

  const handlePauseAgent = async () => {
    if (isAgentRunning) {
      // Stop the agent completely (changed from pause to stop for better reliability)
      try {
        await window.electronAPI.stopAgent()
        setIsAgentRunning(false)
        setAgentStatus(null)
        setChatLoading(false)

        // Clear all pending timeouts
        agentTimeoutsRef.current.forEach(clearTimeout)
        agentTimeoutsRef.current = []

        setTerminalHistory((history) => [
          ...history,
          createTerminalLine("system", "computer stopped by human.")
        ].slice(-80))
      } catch (err) {
        console.error('Error stopping agent:', err)
      }
    }
  }

  const handleStopAgent = async () => {
    // Stop the agent completely - send stop request to Agent S
    try {
      await window.electronAPI.stopAgent()
      setIsAgentRunning(false)
      setAgentStatus(null)
      setChatLoading(false)

      // Clear all pending timeouts
      agentTimeoutsRef.current.forEach(clearTimeout)
      agentTimeoutsRef.current = []

      setTerminalHistory((history) => [
        ...history,
        createTerminalLine("system", "computer stopped by human.")
      ].slice(-80))
    } catch (err) {
      console.error('Error stopping agent:', err)
    }
  }

  // Auto-scroll to bottom when new messages arrive
  useEffect(() => {
    if (isChatOpen && chatMessagesEndRef.current) {
      chatMessagesEndRef.current.scrollIntoView({ behavior: "smooth" })
    }
  }, [terminalHistory, isChatOpen, chatLoading])

  // Listen for current action updates from Flask server
  useEffect(() => {
    const unsubscribe = window.electronAPI.onCurrentActionUpdate((action) => {
      const textSummary =
        (typeof action?.text_summary === "string" && action.text_summary.trim()) ||
        (typeof action?.voice_summary === "string" && action.voice_summary.trim()) ||
        null

      const originalText =
        (typeof action?.original === "string" && action.original.trim()) ||
        null

      const statusText = textSummary ?? originalText
      if (!statusText) return

      setAgentStatus(statusText)
      setIsAgentRunning(true)
      setIsChatOpen(true)

      const historyEntry = originalText ?? statusText
      setTerminalHistory((history) => {
        const nextLine = createTerminalLine("computer", historyEntry)
        const lastLine = history[history.length - 1]

        if (lastLine?.role === nextLine.role && lastLine.text === nextLine.text) {
          return history
        }

        return [...history, nextLine].slice(-80)
      })

      // Check if this is a completion message
      const normalized = statusText.toLowerCase()
      if (
        normalized.includes("completed") ||
        normalized.includes("finished") ||
        normalized.includes("done") ||
        normalized.includes("stopped")
      ) {
        // Reset state after a short delay to show the completion message
        const timeout = setTimeout(() => {
          setIsAgentRunning(false)
          setAgentStatus(null)
          setChatLoading(false)
        }, 2000)
        agentTimeoutsRef.current.push(timeout)
      }
    })

    return () => {
      unsubscribe()
    }
  }, [])


  useEffect(() => {
    const updateDimensions = () => {
      if (contentRef.current) {
        const contentHeight = contentRef.current.scrollHeight
        const contentWidth = contentRef.current.scrollWidth
        window.electronAPI.updateContentDimensions({
          width: contentWidth,
          height: contentHeight
        })
      }
    }

    const resizeObserver = new ResizeObserver(updateDimensions)
    if (contentRef.current) {
      resizeObserver.observe(contentRef.current)
    }
    updateDimensions()

    const cleanupFunctions = [
      window.electronAPI.onScreenshotTaken(() => refetch()),
      window.electronAPI.onResetView(() => refetch()),
      window.electronAPI.onSolutionError((error: string) => {
        showToast(
          "Processing Failed",
          "There was an error processing your screenshots.",
          "error"
        )
        setView("queue")
        console.error("Processing error:", error)
      }),
      window.electronAPI.onProcessingNoScreenshots(() => {
        showToast(
          "No Screenshots",
          "There are no screenshots to process.",
          "neutral"
        )
      })
    ]

    return () => {
      resizeObserver.disconnect()
      cleanupFunctions.forEach((cleanup) => cleanup())
    }
  }, [])

  const handleChatInputChange = (value: string) => {
    setChatInput(value)
  }

  // Track mouse position for close button click-through
  useEffect(() => {
    if (!isChatOpen) return

    let rafId: number | null = null

    const handleMouseMove = (e: MouseEvent) => {
      if (rafId) return

      rafId = requestAnimationFrame(() => {
        if (closeButtonRef.current) {
          const rect = closeButtonRef.current.getBoundingClientRect()
          const isOverButton =
            e.clientX >= rect.left &&
            e.clientX <= rect.right &&
            e.clientY >= rect.top &&
            e.clientY <= rect.bottom

          if (isOverButton) {
            window.electronAPI?.setWindowClickThrough(false)
          }
        }
        rafId = null
      })
    }

    document.addEventListener('mousemove', handleMouseMove)

    return () => {
      document.removeEventListener('mousemove', handleMouseMove)
      if (rafId) cancelAnimationFrame(rafId)
    }
  }, [isChatOpen])


  return (
    <div
      ref={contentRef}
      style={{
        position: "relative",
        width: "100%",
        pointerEvents: "none"
      }}
      className="select-none"
    >
      <div className="bg-transparent w-full" style={{ pointerEvents: "none" }}>
        <div className="px-1 py-4" style={{ pointerEvents: "none" }}>
          <div style={{ pointerEvents: "auto" }}>
            <Toast
              open={toastOpen}
              onOpenChange={setToastOpen}
              variant={toastMessage.variant}
              duration={3000}
            >
              <ToastTitle>{toastMessage.title}</ToastTitle>
              <ToastDescription>{toastMessage.description}</ToastDescription>
            </Toast>
          </div>
          <div style={{ pointerEvents: "auto" }}>
            <QueueCommands
              chatInput={chatInput}
              onChatInputChange={handleChatInputChange}
              onChatSubmit={handleChatSubmit}
              chatLoading={chatLoading}
              agentStatus={agentStatus}
              isAgentRunning={isAgentRunning}
              onPauseAgent={handlePauseAgent}
              isChatOpen={isChatOpen}
              onTogglePopup={handleTogglePopup}
            />
          </div>

          {isChatOpen && (
            <div
              className="crt-shell crt-terminal mt-3 w-full max-w-3xl min-w-[520px] mx-auto p-4 flex flex-col"
              style={{ pointerEvents: "none" }}
            >
              <div className="flex items-center justify-between gap-3 border-b border-[#65ff91]/25 pb-3">
                <div className="flex min-w-0 items-center gap-3">
                  <div className="crt-screen-icon">
                    <SquareTerminal size={18} aria-hidden="true" />
                  </div>
                  <div className="min-w-0">
                    <h3 className="truncate text-[20px] leading-none text-[#d9ffd6]">
                      computer // text ur mac
                    </h3>
                    <p className="truncate text-[15px] leading-none text-[#65ff91]/65">
                      {isAgentRunning
                        ? "live thought stream"
                        : "standing by for the next text"}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <span className={`crt-status-chip ${isAgentRunning ? "crt-status-chip-live" : ""}`}>
                    {isAgentRunning ? "thinking" : "idle"}
                  </span>
                  <button
                    ref={closeButtonRef}
                    onClick={() => setIsChatOpen(false)}
                    className="crt-icon-button"
                    style={{ pointerEvents: "auto" }}
                    title="Close"
                    type="button"
                  >
                    <X size={15} aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div
                className="crt-log mt-3 flex-1 overflow-y-auto pr-1"
                style={{ pointerEvents: "none" }}
              >
                {terminalHistory.length === 0 ? (
                  <div
                    className="crt-line text-[#65ff91]/70"
                    style={{ wordBreak: "break-word", whiteSpace: "pre-wrap" }}
                  >
                    <span className="text-[#65ff91]/35">00:00:00</span>
                    <span className="text-[#d9ffd6]/70">computer</span>
                    <span>waiting for a text from human...</span>
                  </div>
                ) : (
                  terminalHistory.map((line, idx) => (
                    <div
                      key={`${line.time}-${idx}`}
                      className={`crt-line ${terminalRoleClassName[line.role]}`}
                      style={{ wordBreak: "break-word", whiteSpace: "pre-wrap" }}
                    >
                      <span className="text-[#65ff91]/35">{line.time}</span>
                      <span className="text-[#d9ffd6]/70">
                        {terminalRoleLabel[line.role]}
                      </span>
                      <span>{line.text}</span>
                    </div>
                  ))
                )}
                {chatLoading && (
                  <div className="crt-line crt-thinking text-[#65ff91]/80">
                    <span className="text-[#65ff91]/35">{terminalTime()}</span>
                    <span className="text-[#d9ffd6]/70">computer</span>
                    <span>
                      typing back to your phone
                      <span className="crt-cursor" aria-hidden="true" />
                    </span>
                  </div>
                )}
                <div ref={chatMessagesEndRef} />
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default Queue
