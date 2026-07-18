"use strict";
var __importDefault = (this && this.__importDefault) || function (mod) {
    return (mod && mod.__esModule) ? mod : { "default": mod };
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.ApiServerHelper = void 0;
const http_1 = require("http");
const path_1 = __importDefault(require("path"));
const fs_1 = __importDefault(require("fs"));
class ApiServerHelper {
    appState;
    static envLoaded = false;
    server = null;
    listenHost;
    listenPort;
    serverHost;
    serverPort;
    constructor(appState) {
        this.appState = appState;
        ApiServerHelper.ensureEnvLoaded();
        this.listenHost = process.env.UI_HOST || "127.0.0.1";
        this.listenPort = Number(process.env.UI_PORT || 8002);
        this.serverHost = process.env.SERVER_HOST || "127.0.0.1";
        this.serverPort = Number(process.env.SERVER_PORT || 8003);
    }
    static ensureEnvLoaded() {
        if (ApiServerHelper.envLoaded)
            return;
        const candidatePaths = [
            path_1.default.resolve(process.cwd(), ".env"),
            path_1.default.resolve(process.cwd(), "..", ".env"),
            path_1.default.resolve(__dirname, "..", "..", ".env"),
        ];
        for (const envPath of candidatePaths) {
            if (!fs_1.default.existsSync(envPath))
                continue;
            const contents = fs_1.default.readFileSync(envPath, "utf8");
            contents.split(/\r?\n/).forEach((line) => {
                const trimmed = line.trim();
                if (!trimmed || trimmed.startsWith("#"))
                    return;
                const separatorIndex = trimmed.indexOf("=");
                if (separatorIndex === -1)
                    return;
                const key = trimmed.slice(0, separatorIndex).trim();
                const rawValue = trimmed.slice(separatorIndex + 1).trim();
                const value = rawValue.replace(/^['"]|['"]$/g, "");
                if (!(key in process.env)) {
                    process.env[key] = value;
                }
            });
            break;
        }
        ApiServerHelper.envLoaded = true;
    }
    forwardToServer(method, pathName, body = "", headers = {}) {
        return new Promise((resolve, reject) => {
            const requestBody = body ?? "";
            const finalHeaders = { ...headers };
            if (requestBody.length > 0) {
                if (!finalHeaders["Content-Type"]) {
                    finalHeaders["Content-Type"] = "application/json";
                }
                finalHeaders["Content-Length"] =
                    Buffer.byteLength(requestBody).toString();
            }
            const req = (0, http_1.request)({
                hostname: this.serverHost,
                port: this.serverPort,
                path: pathName,
                method,
                headers: finalHeaders,
            }, (res) => {
                let responseData = "";
                res.on("data", (chunk) => {
                    responseData += chunk.toString();
                });
                res.on("end", () => {
                    const statusCode = res.statusCode ?? 0;
                    const contentType = res.headers["content-type"] || "";
                    let parsed = responseData;
                    if (responseData.length > 0 &&
                        /application\/json/i.test(contentType)) {
                        try {
                            parsed = JSON.parse(responseData);
                        }
                        catch (error) {
                            console.warn("Failed to parse JSON response from server:", error);
                        }
                    }
                    if (statusCode >= 400) {
                        const message = typeof parsed === "object" &&
                            parsed !== null &&
                            "error" in parsed
                            ? String(parsed.error)
                            : `Server responded with status ${statusCode}`;
                        reject(new Error(message));
                        return;
                    }
                    resolve(parsed);
                });
            });
            req.on("error", (error) => {
                console.error("Error forwarding to server:", error);
                reject(error);
            });
            if (requestBody.length > 0) {
                req.write(requestBody);
            }
            req.end();
        });
    }
    sendChat(prompt) {
        const payload = JSON.stringify({ Prompt: prompt, prompt });
        return this.forwardToServer("POST", "/api/chat", payload, {
            "Content-Type": "application/json",
        });
    }
    pauseAgent() {
        return this.forwardToServer("GET", "/api/pause");
    }
    resumeAgent() {
        return this.forwardToServer("GET", "/api/resume");
    }
    stopAgent() {
        return this.forwardToServer("GET", "/api/stop");
    }
    start() {
        this.server = (0, http_1.createServer)((req, res) => {
            res.setHeader("Access-Control-Allow-Origin", "*");
            res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
            res.setHeader("Access-Control-Allow-Headers", "Content-Type");
            if (req.method === "OPTIONS") {
                res.writeHead(200);
                res.end();
                return;
            }
            if (req.method === "POST" && req.url === "/api/currentaction") {
                let body = "";
                req.on("data", (chunk) => {
                    body += chunk.toString();
                });
                req.on("end", () => {
                    try {
                        const actionData = JSON.parse(body);
                        console.log("Received current action:", actionData);
                        const mainWindow = this.appState.getMainWindow();
                        if (mainWindow) {
                            mainWindow.webContents.send("current-action-update", actionData);
                        }
                        res.writeHead(200, { "Content-Type": "application/json" });
                        res.end(JSON.stringify({ success: true, received: actionData }));
                    }
                    catch (error) {
                        console.error("Error processing current action:", error);
                        res.writeHead(400, { "Content-Type": "application/json" });
                        res.end(JSON.stringify({ success: false, error: "Invalid request" }));
                    }
                });
            }
            else if (req.method === "POST" && req.url === "/api/chat") {
                let body = "";
                req.on("data", (chunk) => {
                    body += chunk.toString();
                });
                req.on("end", async () => {
                    try {
                        const response = await this.forwardToServer("POST", "/api/chat", body, {
                            "Content-Type": "application/json",
                        });
                        res.writeHead(200, { "Content-Type": "application/json" });
                        res.end(JSON.stringify(response));
                    }
                    catch (error) {
                        console.error("Error forwarding chat to server:", error);
                        res.writeHead(500, { "Content-Type": "application/json" });
                        res.end(JSON.stringify({
                            success: false,
                            error: error?.message || "Unknown error",
                        }));
                    }
                });
            }
            else if (req.method === "GET" && req.url === "/api/stop") {
                console.log("Forwarding stop request to server");
                this.forwardToServer("GET", "/api/stop")
                    .then((response) => {
                    res.writeHead(200, { "Content-Type": "application/json" });
                    res.end(JSON.stringify(response));
                })
                    .catch((error) => {
                    res.writeHead(500, { "Content-Type": "application/json" });
                    res.end(JSON.stringify({
                        success: false,
                        error: error?.message || "Unknown error",
                    }));
                });
            }
            else if (req.method === "GET" && req.url === "/api/pause") {
                console.log("Forwarding pause request to server");
                this.forwardToServer("GET", "/api/pause")
                    .then((response) => {
                    res.writeHead(200, { "Content-Type": "application/json" });
                    res.end(JSON.stringify(response));
                })
                    .catch((error) => {
                    res.writeHead(500, { "Content-Type": "application/json" });
                    res.end(JSON.stringify({
                        success: false,
                        error: error?.message || "Unknown error",
                    }));
                });
            }
            else if (req.method === "GET" && req.url === "/api/resume") {
                console.log("Forwarding resume request to server");
                this.forwardToServer("GET", "/api/resume")
                    .then((response) => {
                    res.writeHead(200, { "Content-Type": "application/json" });
                    res.end(JSON.stringify(response));
                })
                    .catch((error) => {
                    res.writeHead(500, { "Content-Type": "application/json" });
                    res.end(JSON.stringify({
                        success: false,
                        error: error?.message || "Unknown error",
                    }));
                });
            }
            else {
                res.writeHead(404, { "Content-Type": "application/json" });
                res.end(JSON.stringify({ error: "Not found" }));
            }
        });
        this.server.listen(this.listenPort, this.listenHost, () => {
            console.log(`API bridge listening on http://${this.listenHost}:${this.listenPort}`);
        });
    }
    stop() {
        if (this.server) {
            this.server.close();
            this.server = null;
        }
    }
}
exports.ApiServerHelper = ApiServerHelper;
//# sourceMappingURL=ApiServerHelper.js.map