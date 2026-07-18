"use strict";
// ipcHandlers.ts
Object.defineProperty(exports, "__esModule", { value: true });
exports.initializeIpcHandlers = initializeIpcHandlers;
const electron_1 = require("electron");
function initializeIpcHandlers(appState) {
    electron_1.ipcMain.handle("update-content-dimensions", async (event, { width, height }) => {
        if (width && height) {
            appState.setWindowDimensions(width, height);
        }
    });
    electron_1.ipcMain.handle("delete-screenshot", async (event, path) => {
        return appState.deleteScreenshot(path);
    });
    electron_1.ipcMain.handle("server-send-chat", async (_event, prompt) => {
        try {
            const response = await appState.apiServerHelper.sendChat(prompt);
            return response;
        }
        catch (error) {
            console.error("Error sending chat prompt through server:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("server-pause-agent", async () => {
        try {
            const response = await appState.apiServerHelper.pauseAgent();
            return response;
        }
        catch (error) {
            console.error("Error pausing agent via server:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("server-resume-agent", async () => {
        try {
            const response = await appState.apiServerHelper.resumeAgent();
            return response;
        }
        catch (error) {
            console.error("Error resuming agent via server:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("server-stop-agent", async () => {
        try {
            const response = await appState.apiServerHelper.stopAgent();
            return response;
        }
        catch (error) {
            console.error("Error stopping agent via server:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("take-screenshot", async () => {
        try {
            const screenshotPath = await appState.takeScreenshot();
            const preview = await appState.getImagePreview(screenshotPath);
            return { path: screenshotPath, preview };
        }
        catch (error) {
            console.error("Error taking screenshot:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("get-screenshots", async () => {
        console.log({ view: appState.getView() });
        try {
            let previews = [];
            if (appState.getView() === "queue") {
                previews = await Promise.all(appState.getScreenshotQueue().map(async (path) => ({
                    path,
                    preview: await appState.getImagePreview(path)
                })));
            }
            else {
                previews = await Promise.all(appState.getExtraScreenshotQueue().map(async (path) => ({
                    path,
                    preview: await appState.getImagePreview(path)
                })));
            }
            previews.forEach((preview) => console.log(preview.path));
            return previews;
        }
        catch (error) {
            console.error("Error getting screenshots:", error);
            throw error;
        }
    });
    electron_1.ipcMain.handle("toggle-window", async () => {
        appState.toggleMainWindow();
    });
    electron_1.ipcMain.handle("reset-queues", async () => {
        try {
            appState.clearQueues();
            console.log("Screenshot queues have been cleared.");
            return { success: true };
        }
        catch (error) {
            console.error("Error resetting queues:", error);
            return { success: false, error: error.message };
        }
    });
    electron_1.ipcMain.handle("quit-app", () => {
        electron_1.app.quit();
    });
    electron_1.ipcMain.handle("set-window-click-through", async (_, clickThrough) => {
        const mainWindow = appState.getMainWindow();
        if (mainWindow) {
            mainWindow.setIgnoreMouseEvents(clickThrough, { forward: true });
        }
    });
    // Window movement handlers
    electron_1.ipcMain.handle("move-window-left", async () => {
        appState.moveWindowLeft();
    });
    electron_1.ipcMain.handle("move-window-right", async () => {
        appState.moveWindowRight();
    });
    electron_1.ipcMain.handle("move-window-up", async () => {
        appState.moveWindowUp();
    });
    electron_1.ipcMain.handle("move-window-down", async () => {
        appState.moveWindowDown();
    });
    electron_1.ipcMain.handle("center-and-show-window", async () => {
        appState.centerAndShowWindow();
    });
}
//# sourceMappingURL=ipcHandlers.js.map