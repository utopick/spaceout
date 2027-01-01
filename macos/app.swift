import Cocoa
import WebKit

// Native window for Space Out: starts the bundled server, shows the dashboard in a window,
// and stops the server when the app quits. Built by build_app.sh.
let url = URL(string: "http://127.0.0.1:\(ProcessInfo.processInfo.environment["SPACE_OUT_PORT"] ?? "8737")/")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    let server = Process()
    let web = WKWebView(frame: .zero)
    var window: NSWindow!
    var page = url

    // keyed: hand the page the API key (in the URL fragment, which never leaves this process).
    // Only done once our own server has said READY, so a program squatting on the port can't collect it.
    func load(keyed: Bool) {
        let key = (try? String(contentsOfFile: NSHomeDirectory() + "/.space_out/token", encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        page = keyed && key != nil ? URL(string: url.absoluteString + "#k=" + key!)! : url
        web.load(URLRequest(url: page))
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        server.executableURL = URL(fileURLWithPath: "/bin/sh")
        server.currentDirectoryURL = Bundle.main.resourceURL
        // the bundled Python first; the system's if it is missing or built for the other CPU type
        server.arguments = ["-c", """
            export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
            PY="$PWD/python/bin/python3"; "$PY" -B -c pass 2>/dev/null || PY=python3
            exec "$PY" -I -B server.py --no-browser
            """]
        server.terminationHandler = { p in
            DispatchQueue.main.async {
                // 3 = another copy already serves the dashboard: keep the window, it shows that one
                if p.terminationStatus == 3 { self.load(keyed: false); return }
                if p.terminationReason == .exit && p.terminationStatus != 0 {
                    let a = NSAlert()
                    a.messageText = "Space Out couldn't start"
                    a.informativeText = "Its scanner needs Python 3, and none was found on this Mac."
                    a.runModal()
                }
                NSApp.terminate(nil)  // also how the page's Quit button closes the app
            }
        }
        let out = Pipe()
        server.standardOutput = out
        out.fileHandleForReading.readabilityHandler = { fh in
            let text = String(data: fh.availableData, encoding: .utf8) ?? ""
            if text.isEmpty || text.contains("READY") { fh.readabilityHandler = nil }
            if text.contains("READY") { DispatchQueue.main.async { self.load(keyed: true) } }
        }
        try? server.run()

        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Space Out"
        window.minSize = NSSize(width: 920, height: 640)
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { w.load(URLRequest(url: self.page)) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ n: Notification) { if server.isRunning { server.terminate() } }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)

// Without a menu there is no Cmd+Q, and no copy/paste in the filter box.
let menu = NSMenu()
let appMenu = NSMenu()
appMenu.addItem(withTitle: "Hide Space Out", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
appMenu.addItem(withTitle: "Quit Space Out", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
let edit = NSMenu(title: "Edit")
edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
let win = NSMenu(title: "Window")
win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
for m in [appMenu, edit, win] {
    let item = NSMenuItem()
    item.submenu = m
    menu.addItem(item)
}
app.mainMenu = menu
app.run()
