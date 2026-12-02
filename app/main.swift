// Starshelf — a small native macOS shell around star_lists_ui.py.
//
// The app starts the bundled Python backend (127.0.0.1 only), shows its page in a WKWebView,
// opens GitHub links in your normal browser, and stops the backend when you quit. Quitting
// while GitHub is being written to asks first, because that would interrupt the write.
//
// Language: English or Simplified Chinese. The page has the switch; it tells the app (message
// handler "starshelf"), which keeps the choice in the user default SLLanguage and uses it for its
// menus, dialogs and status pages, for the backend (--lang) and as the page's first-run default.
//
// Menus and shortcuts: keys go to the page first; the page handles its shortcuts and calls
// preventDefault, so the menu item with the same key does not fire again. Choosing a menu item with
// the mouse sends the command to the page (window.starshelfCommand, arguments passed separately, never
// spliced into the script). The page reports its state (message "state"), which enables and checks
// the menu items. Messages are accepted only from the backend's own page (main frame, http,
// 127.0.0.1, the backend's port). Unapplied changes show as the close button's dot and a Dock badge.

import Cocoa
import WebKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
                         WKScriptMessageHandler, NSMenuItemValidation {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var server: Process?
    private var serverURL: URL?
    private var outData = Data()
    private var errData = Data()
    private var quitting = false
    private var reusedInstance = false

    // MARK: - Language

    private var lang: String {
        if let saved = UserDefaults.standard.string(forKey: "SLLanguage"), saved == "zh" || saved == "en" { return saved }
        return (Locale.preferredLanguages.first ?? "").hasPrefix("zh") ? "zh" : "en"
    }

    private func L(_ zh: String, _ en: String) -> String { lang == "zh" ? zh : en }

    // MARK: - Page messages

    /// What the page last reported; it decides which menu items are enabled or checked.
    private struct PageState {
        var ready = false, canUndo = false, canRedo = false, running = false, chatOpen = false
        var hasUnstar = false, typing = false, listsFull = false
        var changes = 0
        var modal = "none", view = "all"
    }
    private var page = PageState() {
        didSet { showUnapplied() }
    }

    /// Unapplied draft changes: the dot in the close button and a number on the Dock icon.
    private func showUnapplied() {
        let n = page.ready ? page.changes : 0
        window?.isDocumentEdited = n > 0
        NSApp.dockTile.badgeLabel = n > 0 ? String(n) : nil
    }

    /// Only the backend's own page, in the main frame, may talk to the app.
    private func trusted(_ message: WKScriptMessage) -> Bool {
        let origin = message.frameInfo.securityOrigin
        guard message.frameInfo.isMainFrame, let port = serverURL?.port else { return false }
        return origin.protocol == "http" && origin.host == "127.0.0.1" && origin.port == port
    }

    /// The page reports its language (on load and when the user switches it) and its state.
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard trusted(message), let body = message.body as? [String: Any] else { return }
        if let new = body["lang"] as? String, new == "zh" || new == "en",
           new != UserDefaults.standard.string(forKey: "SLLanguage") {
            UserDefaults.standard.set(new, forKey: "SLLanguage")
            buildMenu()
        }
        if let st = body["state"] as? [String: Any] {
            var next = PageState()
            next.ready = st["ready"] as? Bool ?? false
            if (st["v"] as? Int) == 1 {   // unknown versions: only "ready" is read
                next.canUndo = st["canUndo"] as? Bool ?? false
                next.canRedo = st["canRedo"] as? Bool ?? false
                next.running = st["running"] as? Bool ?? false
                next.chatOpen = st["chatOpen"] as? Bool ?? false
                next.hasUnstar = st["hasUnstar"] as? Bool ?? false
                next.typing = st["typing"] as? Bool ?? false
                next.listsFull = st["listsFull"] as? Bool ?? false
                next.changes = st["changes"] as? Int ?? 0
                if let m = st["modal"] as? String, ["none", "list", "review", "backup", "shortcuts", "other"].contains(m) { next.modal = m }
                if let v = st["view"] as? String, ["all", "none", "unstar", "list"].contains(v) { next.view = v }
            }
            page = next
        }
    }

    /// The backend's URL plus the language hint the page uses until it has its own choice.
    private var pageURL: URL? {
        serverURL.flatMap { URL(string: $0.absoluteString + "&lang=\(lang)") }
    }

    // MARK: - Launch

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.userContentController.add(self, name: "starshelf")
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsMagnification = true
        webView.underPageBackgroundColor = Self.panelColor  // no white flash before the first paint in dark mode

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Starshelf"
        // One surface: the transparent title bar takes the page's panel colour, so it and the page's
        // top bar read as a single band. Dragging, the traffic lights and double-click stay native.
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.titlebarSeparatorStyle = .none
        window.backgroundColor = Self.panelColor
        window.minSize = NSSize(width: 760, height: 520)
        window.contentView = webView
        window.delegate = self
        window.isReleasedWhenClosed = false
        if !window.setFrameUsingName("StarshelfMain") { window.center() }
        window.setFrameAutosaveName("StarshelfMain")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        showPage(title: L("正在启动 Starshelf", "Starting Starshelf"),
                 body: L("正在从 GitHub 读取你的 star 和列表…", "Reading your stars and lists from GitHub…"), spinning: true)
        startServer()
    }

    /// The page's `--panel` colour: #FFFFFF in light mode, #151A23 in dark mode.
    private static let panelColor = NSColor(name: "StarshelfPanel") { appearance in
        let dark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        return hex(dark ? 0x151A23 : 0xFFFFFF)
    }

    private static func hex(_ v: Int) -> NSColor {
        NSColor(srgbRed: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255,
                 blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }

    // MARK: - Backend

    private var resources: String { Bundle.main.resourcePath ?? "." }

    // A setting comes from the user's defaults first (`defaults write <bundle id> SLDataDir ...`),
    // then from Info.plist.
    private func setting(_ key: String) -> String? {
        UserDefaults.standard.string(forKey: key) ?? Bundle.main.object(forInfoDictionaryKey: key) as? String
    }

    private var dataDir: String {
        NSString(string: setting("SLDataDir") ?? "~/Library/Application Support/Starshelf").expandingTildeInPath
    }

    private func findPython() -> String? {
        let home = NSHomeDirectory()
        var candidates: [String] = []
        if let custom = setting("SLPython") { candidates.append(NSString(string: custom).expandingTildeInPath) }
        candidates += ["\(home)/miniconda3/bin/python3", "\(home)/anaconda3/bin/python3",
                       "\(home)/miniforge3/bin/python3", "/opt/homebrew/bin/python3",
                       "/usr/local/bin/python3", "/usr/bin/python3"]
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    private func startServer() {
        guard let python = findPython() else {
            showPage(title: L("找不到 Python 3", "Python 3 not found"),
                     body: L("Starshelf 需要 Python 3。请先安装（例如在终端运行 brew install python），然后重新打开。",
                             "Starshelf needs Python 3. Install it (for example, run brew install python in a terminal), then open Starshelf again."))
            return
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-u", "-B", "\(resources)/star_lists_ui.py",
                             "--no-browser", "--exit-with-parent", "--dir", dataDir, "--lang", lang]
        var env = ProcessInfo.processInfo.environment
        let home = NSHomeDirectory()
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(home)/miniconda3/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"  // never write __pycache__ into the signed app bundle
        process.environment = env

        let out = Pipe()
        let err = Pipe()
        process.standardOutput = out
        process.standardError = err
        out.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { MainActor.assumeIsolated { self.gotOutput(data) } }
        }
        err.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { MainActor.assumeIsolated { self.errData.append(data) } }
        }
        process.terminationHandler = { proc in
            let status = proc.terminationStatus
            // give the pipes a moment to deliver the last lines before reporting
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                MainActor.assumeIsolated { self.serverEnded(status) }
            }
        }
        do {
            try process.run()
            server = process
        } catch {
            showPage(title: L("无法启动后台程序", "Cannot start the backend"), body: error.localizedDescription)
        }
    }

    private func gotOutput(_ data: Data) {
        outData.append(data)
        guard serverURL == nil else { return }
        let text = String(decoding: outData, as: UTF8.self)
        if let range = text.range(of: #"http://127\.0\.0\.1:\d+/#t=[A-Za-z0-9_\-]+"#, options: .regularExpression),
           let url = URL(string: String(text[range])) {
            serverURL = url
            reusedInstance = text.contains("已在运行") || text.contains("already running")
            if let page = pageURL { webView.load(URLRequest(url: page)) }
        }
    }

    private func serverEnded(_ status: Int32) {
        server = nil
        if quitting || (reusedInstance && status == 0) { return }
        let log = (String(decoding: errData, as: UTF8.self) + "\n" + String(decoding: outData, as: UTF8.self))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        var hint = L("请退出 Starshelf 后重新打开。", "Quit Starshelf and open it again.")
        if log.contains("No GitHub token") || log.contains("HTTP 401") {
            hint = L("GitHub 登录信息无效。请在终端运行 gh auth login，然后重新打开 Starshelf。",
                     "The GitHub sign-in is not valid. Run gh auth login in a terminal, then open Starshelf again.")
        }
        serverURL = nil
        showPage(title: L("Starshelf 的后台程序停止了", "The Starshelf backend stopped"), body: hint,
                 detail: log.isEmpty ? L("退出码 \(status)", "Exit code \(status)") : String(log.suffix(6000)))
    }

    private func stopServer() {
        quitting = true
        guard let process = server, process.isRunning else { return }
        process.terminate()  // SIGTERM: the backend shuts down cleanly and removes its lock file
        let deadline = Date().addingTimeInterval(3)
        while process.isRunning && Date() < deadline { usleep(50_000) }
        if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    }

    // MARK: - Quit (⌘Q, closing the window)

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)  // same safety check as ⌘Q; the window stays if the user cancels
        return false
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateNow }
        guard let url = serverURL, let port = url.port,
              let jobURL = URL(string: "http://127.0.0.1:\(port)/api/job") else {
            stopServer()
            return .terminateNow
        }
        let token = (url.fragment ?? "").replacingOccurrences(of: "t=", with: "")
        var request = URLRequest(url: jobURL)
        request.setValue(token, forHTTPHeaderField: "X-Session")
        request.timeoutInterval = 3
        URLSession.shared.dataTask(with: request) { data, _, _ in
            // immutable values only cross to the main thread (Swift 6 strict concurrency)
            let obj = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let running = (obj?["status"] as? String) == "running"
            DispatchQueue.main.async { MainActor.assumeIsolated { self.confirmQuit(running: running) } }
        }.resume()
        return .terminateLater
    }

    private func confirmQuit(running: Bool) {
        if running {
            let alert = NSAlert()
            alert.messageText = L("正在写入 GitHub", "Writing to GitHub")
            alert.informativeText = L("现在退出会中断写入。已经写入的部分会保留，下次打开后点「查看剩余修改」就能继续。",
                                      "Quitting now interrupts the write. The part already written stays; next time, click “Review remaining changes” to continue.")
            alert.addButton(withTitle: L("继续等待", "Keep Waiting"))
            alert.addButton(withTitle: L("仍然退出", "Quit Anyway"))
            if alert.runModal() == .alertFirstButtonReturn {
                NSApp.reply(toApplicationShouldTerminate: false)
                return
            }
        }
        stopServer()
        NSApp.reply(toApplicationShouldTerminate: true)
    }

    // MARK: - Web view

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.allow); return }
        if url.scheme == "about" || url.host == "127.0.0.1" || url.host == "localhost" {
            decisionHandler(.allow)
            return
        }
        if url.scheme == "http" || url.scheme == "https" { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)  // includes files dropped onto the window
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)  // repo links (target=_blank) open in your browser
        }
        return nil
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        page = PageState()
        if let url = pageURL { webView.load(URLRequest(url: url)) }
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        page = PageState()  // menu commands stay off until the new page says it is ready
    }

    private func esc(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;")
    }

    private func showPage(title: String, body: String, spinning: Bool = false, detail: String? = nil) {
        let pre = detail.map { "<pre>\(esc($0))</pre>" } ?? ""
        let html = """
        <!doctype html><html lang="\(lang == "zh" ? "zh-CN" : "en")"><head><meta charset="utf-8">
        <meta name="color-scheme" content="light dark"><style>
        :root{--paper:#F3F4F6;--panel:#FFFFFF;--sunk:#F6F7F9;--ink:#161B26;--ink-2:#4D5668;--ink-3:#687083;--accent:#2B59D1;
              --font-sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Hiragino Sans GB",system-ui,sans-serif;
              --font-mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,monospace;color-scheme:light dark}
        @media (prefers-color-scheme:dark){:root{--paper:#0E1219;--panel:#151A23;--sunk:#1B212B;--ink:#E7EAF0;--ink-2:#AAB2C1;
              --ink-3:#8A93A5;--accent:#82A5FF;}}
        html,body{height:100%;margin:0}
        body{display:grid;place-items:center;background:var(--panel);color:var(--ink);
             font:13px/1.5 var(--font-sans);-webkit-font-smoothing:antialiased}
        main{max-width:640px;padding:32px;text-align:center}
        svg{width:40px;height:40px} path{fill:var(--ink-3)}
        .spin{animation:t 2.4s linear infinite} @keyframes t{to{transform:rotate(360deg)}}
        h1{font-size:20px;line-height:26px;font-weight:600;margin:14px 0 6px} p{color:var(--ink-2);margin:0}
        pre{text-align:left;white-space:pre-wrap;background:var(--sunk);border-radius:8px;padding:12px 14px;
            font:12px/1.45 var(--font-mono);max-height:50vh;overflow:auto;margin-top:16px}
        @media (prefers-reduced-motion:reduce){.spin{animation:none}}
        </style></head><body><main>
        <svg class="\(spinning ? "spin" : "")" viewBox="0 0 24 24"><path d="M12 2.6l2.83 6.08 6.67.72-4.98 4.5 1.4 6.56L12 17.1l-5.92 3.36 1.4-6.56-4.98-4.5 6.67-.72z"/></svg>
        <h1>\(esc(title))</h1><p>\(esc(body))</p>\(pre)
        </main></body></html>
        """
        page = PageState()
        webView.loadHTMLString(html, baseURL: nil)
    }

    // MARK: - Menus

    @objc private func showDataFolder(_ sender: Any?) {
        try? FileManager.default.createDirectory(atPath: dataDir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(URL(fileURLWithPath: dataDir))
    }

    @objc private func openInBrowser(_ sender: Any?) {
        if let url = pageURL { NSWorkspace.shared.open(url) }
    }

    @objc private func reloadPage(_ sender: Any?) {
        if let url = pageURL { webView.load(URLRequest(url: url)) } else { webView.reload() }
    }

    // MARK: - Commands for the page

    /// The only command ids the menus may send to the page.
    private enum WebCommand: String {
        case listNew = "list.new", draftPreview = "draft.preview", githubRefresh = "github.refresh"
        case backupsOpen = "backups.open", draftDiscard = "draft.discard"
        case editUndo = "edit.undo", editRedo = "edit.redo", editSelectAll = "edit.selectAll", searchFocus = "search.focus"
        case viewAll = "view.all", viewNone = "view.none", viewUnstar = "view.unstar"
        case chatToggle = "chat.toggle", helpShortcuts = "help.shortcuts"
    }

    @objc private func menuCommand(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, WebCommand(rawValue: id) != nil else { return }
        guard page.ready else { NSSound.beep(); return }
        webView.callAsyncJavaScript(
            "return (window.starshelfCommand ? window.starshelfCommand(id, 'menu') : 'unready');",
            arguments: ["id": id], in: nil, in: .page) { [weak self] result in
                // "ok" and "blocked" need nothing more ("blocked" is silent on purpose)
                if case .success(let value) = result, let answer = value as? String, answer == "native" {
                    MainActor.assumeIsolated { self?.forwardNative(id) }
                }
            }
    }

    /// A text field has the focus: let the web view do the text editing itself.
    private func forwardNative(_ id: String) {
        let selectors: [String: Selector] = ["edit.undo": Selector(("undo:")), "edit.redo": Selector(("redo:")),
                                             "edit.selectAll": #selector(NSText.selectAll(_:))]
        if let sel = selectors[id] { NSApp.sendAction(sel, to: nil, from: self) }
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        guard item.action == #selector(menuCommand(_:)), let id = item.representedObject as? String,
              let cmd = WebCommand(rawValue: id) else { return true }
        let p = page, free = p.ready && p.modal == "none"
        switch cmd {
        case .viewAll: item.state = p.view == "all" ? .on : .off
        case .viewNone: item.state = p.view == "none" ? .on : .off
        case .viewUnstar: item.state = p.view == "unstar" ? .on : .off
        case .chatToggle: item.state = p.chatOpen ? .on : .off
        default: break
        }
        switch cmd {
        case .listNew: return free && !p.running && !p.listsFull
        case .draftPreview: return p.ready && (p.changes > 0 || p.running) && (p.modal == "none" || p.modal == "review")
        case .githubRefresh: return free && p.changes == 0 && !p.running
        case .backupsOpen: return free
        case .draftDiscard: return free && p.changes > 0 && !p.running
        case .editUndo: return p.typing || (free && p.canUndo)
        case .editRedo: return p.typing || (free && p.canRedo)
        case .editSelectAll: return p.typing || free
        case .viewUnstar: return free && p.hasUnstar
        case .searchFocus, .viewAll, .viewNone, .chatToggle: return free
        case .helpShortcuts: return p.ready && (p.modal == "none" || p.modal == "shortcuts")
        }
    }

    @objc private func zoomIn(_ sender: Any?) { webView.pageZoom = min(webView.pageZoom + 0.1, 2.0) }
    @objc private func zoomOut(_ sender: Any?) { webView.pageZoom = max(webView.pageZoom - 0.1, 0.6) }
    @objc private func zoomReset(_ sender: Any?) { webView.pageZoom = 1.0 }

    private func command(_ menu: NSMenu, _ title: String, _ id: WebCommand, _ key: String = "",
                         _ mods: NSEvent.ModifierFlags = .command) {
        let item = menu.addItem(withTitle: title, action: #selector(menuCommand(_:)), keyEquivalent: key)
        item.keyEquivalentModifierMask = mods
        item.representedObject = id.rawValue
        item.target = self
    }

    @discardableResult
    private func native(_ menu: NSMenu, _ title: String, _ action: Selector, _ key: String = "",
                        _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
        let item = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
        item.keyEquivalentModifierMask = mods
        item.target = target
        return item
    }

    private func submenu(_ main: NSMenu, _ menu: NSMenu) {
        let item = NSMenuItem()
        item.submenu = menu
        main.addItem(item)
    }

    private func buildMenu() {
        let main = NSMenu()

        let app = NSMenu()
        native(app, L("关于 Starshelf", "About Starshelf"), #selector(NSApplication.orderFrontStandardAboutPanel(_:)))
        app.addItem(.separator())
        native(app, L("在访达中显示数据文件夹", "Show Data Folder in Finder"), #selector(showDataFolder(_:)), target: self)
        native(app, L("在浏览器中打开", "Open in Browser"), #selector(openInBrowser(_:)), target: self)
        app.addItem(.separator())
        native(app, L("隐藏 Starshelf", "Hide Starshelf"), #selector(NSApplication.hide(_:)), "h")
        native(app, L("隐藏其他", "Hide Others"), #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option])
        native(app, L("全部显示", "Show All"), #selector(NSApplication.unhideAllApplications(_:)))
        app.addItem(.separator())
        native(app, L("退出 Starshelf", "Quit Starshelf"), #selector(NSApplication.terminate(_:)), "q")
        submenu(main, app)

        let file = NSMenu(title: L("文件", "File"))
        command(file, L("新建列表…", "New List…"), .listNew, "n")
        file.addItem(.separator())
        command(file, L("预览修改…", "Preview Changes…"), .draftPreview, "\r")
        command(file, L("从 GitHub 重新读取", "Refresh from GitHub"), .githubRefresh, "r")
        command(file, L("备份与恢复…", "Backups and Restore…"), .backupsOpen)
        file.addItem(.separator())
        command(file, L("放弃全部修改", "Discard All Changes"), .draftDiscard)
        file.addItem(.separator())
        native(file, L("关闭窗口", "Close Window"), #selector(NSWindow.performClose(_:)), "w")
        submenu(main, file)

        // Undo, redo and select all go to the page; in a text field the page answers "native" and the
        // web view edits the text. Cut, copy and paste are always native.
        let edit = NSMenu(title: L("编辑", "Edit"))
        command(edit, L("撤销", "Undo"), .editUndo, "z")
        command(edit, L("重做", "Redo"), .editRedo, "z", [.command, .shift])
        edit.addItem(.separator())
        native(edit, L("剪切", "Cut"), #selector(NSText.cut(_:)), "x")
        native(edit, L("拷贝", "Copy"), #selector(NSText.copy(_:)), "c")
        native(edit, L("粘贴", "Paste"), #selector(NSText.paste(_:)), "v")
        command(edit, L("全选", "Select All"), .editSelectAll, "a")
        edit.addItem(.separator())
        command(edit, L("查找仓库", "Find Repositories"), .searchFocus, "f")
        submenu(main, edit)

        let view = NSMenu(title: L("显示", "View"))
        command(view, L("全部 star", "All Stars"), .viewAll, "1")
        command(view, L("不在任何列表", "In No List"), .viewNone, "2")
        command(view, L("将取消 star", "To Be Unstarred"), .viewUnstar, "3")
        view.addItem(.separator())
        command(view, L("AI 助手", "AI Assistant"), .chatToggle, "i")
        view.addItem(.separator())
        native(view, L("实际大小", "Actual Size"), #selector(zoomReset(_:)), "0", target: self)
        native(view, L("放大", "Zoom In"), #selector(zoomIn(_:)), "+", target: self)
        let zoomEq = native(view, L("放大", "Zoom In"), #selector(zoomIn(_:)), "=", target: self)
        zoomEq.isHidden = true                      // ⌘= also zooms in (same key as + without shift)
        zoomEq.allowsKeyEquivalentWhenHidden = true
        native(view, L("缩小", "Zoom Out"), #selector(zoomOut(_:)), "-", target: self)
        view.addItem(.separator())
        native(view, L("重新载入页面", "Reload Page"), #selector(reloadPage(_:)), "r", [.command, .option], target: self)
        native(view, L("进入全屏幕", "Enter Full Screen"), #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])
        submenu(main, view)

        let win = NSMenu(title: L("窗口", "Window"))
        native(win, L("最小化", "Minimize"), #selector(NSWindow.performMiniaturize(_:)), "m")
        native(win, L("缩放", "Zoom"), #selector(NSWindow.performZoom(_:)))
        win.addItem(.separator())
        native(win, L("前置全部窗口", "Bring All to Front"), #selector(NSApplication.arrangeInFront(_:)))
        submenu(main, win)

        let help = NSMenu(title: L("帮助", "Help"))
        command(help, L("键盘快捷键", "Keyboard Shortcuts"), .helpShortcuts, "/")
        submenu(main, help)

        NSApp.mainMenu = main
        NSApp.windowsMenu = win
        NSApp.helpMenu = help
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.regular)
    app.run()
}
