import React from "react"
import ReactDOM from "react-dom/client"
import App from "./App"
import "./index.css"

type CurrentAction = {
  original: string
  text_summary: string
  voice_summary: string
  mode?: string
}

if (!window.electronAPI && import.meta.env.DEV) {
  const currentActionListeners = new Set<(action: CurrentAction) => void>()

  const emitMockAction = (action: CurrentAction) => {
    currentActionListeners.forEach((listener) => listener(action))
  }

  const subscribeCurrentAction = (callback: (action: CurrentAction) => void) => {
    currentActionListeners.add(callback)
    return () => currentActionListeners.delete(callback)
  }

  const noopSubscription = () => () => undefined

  window.electronAPI = {
    updateContentDimensions: async () => undefined,
    getScreenshots: async () => [],
    setWindowClickThrough: async () => undefined,
    onUnauthorized: noopSubscription,
    onScreenshotTaken: noopSubscription,
    onProcessingNoScreenshots: noopSubscription,
    onResetView: noopSubscription,
    takeScreenshot: async () => undefined,
    deleteScreenshot: async () => ({ success: true }),
    onSolutionStart: noopSubscription,
    onSolutionError: noopSubscription,
    onSolutionSuccess: noopSubscription,
    onProblemExtracted: noopSubscription,
    onDebugSuccess: noopSubscription,
    onDebugStart: noopSubscription,
    onDebugError: noopSubscription,
    moveWindowLeft: async () => undefined,
    moveWindowRight: async () => undefined,
    moveWindowUp: async () => undefined,
    moveWindowDown: async () => undefined,
    quitApp: async () => undefined,
    sendChatPrompt: async (prompt: string) => {
      [
        `human asked: ${prompt}`,
        "checking the visible mac context",
        "deciding what to open and what to read",
        "drafting the answer in plain english",
        "done - ready to text back"
      ].forEach((text, index) => {
        window.setTimeout(() => {
          emitMockAction({
            original: text,
            text_summary: text,
            voice_summary: "",
            mode: "preview"
          })
        }, 520 * (index + 1))
      })

      return { success: true, preview: true }
    },
    pauseAgent: async () => undefined,
    resumeAgent: async () => undefined,
    stopAgent: async () => {
      emitMockAction({
        original: "stopped by human",
        text_summary: "stopped",
        voice_summary: "",
        mode: "preview"
      })
      return { success: true, preview: true }
    },
    onCurrentActionUpdate: subscribeCurrentAction,
    invoke: async () => undefined
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
)
