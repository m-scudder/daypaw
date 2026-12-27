// The DayPaw cat in the menu bar: a small icon and a menu, nothing else.
// It reads DayPaw's status file (counters, times and problem flags, never the activity itself)
// and starts DayPaw's own commands. No network code.
//
// menu --python <path> --root <code folder> --data <data folder> --labels <com.daypaw>
// menu ... --print                 print the menu for the current status and quit
// menu ... --press <title>         do what that menu item does and quit (for tests)
// menu --snapshot <file.png>       draw the icons and quit (for checking the art)
import AppKit

enum Face: CaseIterable { case awake, asleep, worried }

/// A cat's head in one colour; macOS tints it to suit the menu bar.
func icon(_ face: Face) -> NSImage {
    let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
        guard let c = NSGraphicsContext.current?.cgContext else { return false }
        NSColor.black.setFill(); NSColor.black.setStroke()
        for s: CGFloat in [-1, 1] {
            let ear = NSBezierPath()
            ear.move(to: NSPoint(x: 9 + s * 7.6, y: 8.5)); ear.line(to: NSPoint(x: 9 + s * 7.1, y: 16.6)); ear.line(to: NSPoint(x: 9 + s * 1.6, y: 13.2)); ear.close()
            ear.lineJoinStyle = .round; ear.lineWidth = 1; ear.fill(); ear.stroke()
        }
        NSBezierPath(ovalIn: NSRect(x: 0.9, y: 1.6, width: 16.2, height: 12.8)).fill()
        c.setBlendMode(.clear)
        for s: CGFloat in [-1, 1] {
            let x = 9 + s * 3.5
            if face == .asleep {
                let lid = NSBezierPath(); lid.move(to: NSPoint(x: x - 1.8, y: 8.6)); lid.curve(to: NSPoint(x: x + 1.8, y: 8.6), controlPoint1: NSPoint(x: x - 1, y: 7), controlPoint2: NSPoint(x: x + 1, y: 7))
                lid.lineWidth = 1.3; lid.lineCapStyle = .round; lid.stroke()
            } else { NSBezierPath(ovalIn: NSRect(x: x - 1.25, y: 6.9, width: 2.5, height: 3.3)).fill() }
        }
        if face == .worried {
            NSBezierPath(ovalIn: NSRect(x: 10.6, y: -1.4, width: 9, height: 9)).fill()
            c.setBlendMode(.normal)
            NSBezierPath(ovalIn: NSRect(x: 11.6, y: -0.4 + 0.4, width: 6.4, height: 6.4)).fill()
            c.setBlendMode(.clear)
            NSBezierPath(rect: NSRect(x: 14.2, y: 2.7, width: 1.2, height: 2.6)).fill(); NSBezierPath(rect: NSRect(x: 14.2, y: 1.1, width: 1.2, height: 1.1)).fill()
        } else {
            let nose = NSBezierPath(); nose.move(to: NSPoint(x: 7.9, y: 5.9)); nose.line(to: NSPoint(x: 10.1, y: 5.9)); nose.line(to: NSPoint(x: 9, y: 4.5)); nose.close(); nose.fill()
        }
        return true
    }
    image.isTemplate = true
    return image
}

func option(_ name: String) -> String? {
    let a = CommandLine.arguments; guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }; return a[i + 1]
}

func duration(_ seconds: Int) -> String {
    seconds < 3600 ? "\(seconds / 60)m" : "\(seconds / 3600)h \(String(format: "%02d", seconds % 3600 / 60))m"
}

struct Status {
    var face = Face.worried, line = "Not recording", detail: String?, fix = false, paused = false

    init(_ data: URL) {
        let fm = FileManager.default
        guard let raw = try? Data(contentsOf: data.appendingPathComponent("status.json")),
              let s = try? JSONSerialization.jsonObject(with: raw) as? [String: Any] else { fix = true; return }
        let pause = data.appendingPathComponent("pause"), result = s["last_result"] as? String
        if Date().timeIntervalSince1970 - (s["last_tick_utc"] as? Double ?? 0) > 60 { fix = true; return }
        if let today = s["active_today"] as? Int, today >= 60, let day = s["active_day"] as? String, day == Status.today { detail = "\(duration(today)) active today" }
        if fm.fileExists(atPath: pause.path) {
            face = .asleep; paused = true; line = "Paused"
            if let text = try? String(contentsOf: pause, encoding: .utf8), let until = Double(text.trimmingCharacters(in: .whitespacesAndNewlines)) {
                line = "Paused until " + DateFormatter.localizedString(from: Date(timeIntervalSince1970: until), dateStyle: .none, timeStyle: .short)
            }
            return
        }
        if result == "config-error" { line = "Settings file is broken"; return }
        if result == "adapter-error" { line = "Can't see your windows"; fix = true; return }
        if let p = s["problems"] as? [String], !p.isEmpty { line = "Permission missing"; fix = true; return }
        if let raw = try? Data(contentsOf: data.appendingPathComponent("notes.json")),
           let n = try? JSONSerialization.jsonObject(with: raw) as? [String: Any], n["blocked"] as? Bool == true { line = "Notes can't be saved"; fix = true; return }
        face = .awake; line = "Recording"
    }
    static var today: String { let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"; return f.string(from: Date()) }
}

final class MenuCat: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let python: String, root: String, data: URL, labels: String
    var busy: Timer?, running: Process?, item: NSStatusItem?, shown: Face?
    let binary = CommandLine.arguments[0]
    lazy var born = MenuCat.stamp(binary)
    var missing = 0

    init(python: String, root: String, data: URL, labels: String) { self.python = python; self.root = root; self.data = data; self.labels = labels }

    static func stamp(_ path: String) -> UInt64? { (try? FileManager.default.attributesOfItem(atPath: (path as NSString).resolvingSymlinksInPath))?[.systemFileNumber] as? UInt64 }

    func applicationDidFinishLaunching(_ n: Notification) {
        _ = born
        let bar = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        bar.autosaveName = "DayPaw"
        let menu = NSMenu(); menu.delegate = self; menu.autoenablesItems = false
        bar.menu = menu; item = bar
        look()
        let timer = Timer(timeInterval: 5, repeats: true) { [weak self] _ in self?.look() }
        timer.tolerance = 1; RunLoop.main.add(timer, forMode: .common)
    }

    func look() {
        if let now = MenuCat.stamp(binary) { missing = 0; if now != born { exit(1) } }  // updated: launchd starts the new one
        else { missing += 1; if missing > 12 { exit(0) } }  // removed
        let s = Status(data)
        if s.face != shown { shown = s.face; item?.button?.image = icon(s.face) }
        let words = ["DayPaw", s.line, s.detail].compactMap { $0 }.joined(separator: ", ")
        item?.button?.toolTip = words; item?.button?.setAccessibilityLabel(words)
    }

    func menuNeedsUpdate(_ menu: NSMenu) { look(); fill(menu) }

    func fill(_ menu: NSMenu) {
        let s = Status(data)
        menu.removeAllItems()
        func add(_ title: String, _ action: Selector?, _ value: Any? = nil) {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: ""); i.target = self; i.isEnabled = action != nil; i.representedObject = value
            menu.addItem(i)
        }
        add(s.line, nil)
        if let detail = s.detail { add(detail, nil) }
        if s.fix { add("Fix This…", #selector(fix)) }
        menu.addItem(.separator())
        add("Open Today", #selector(show), "today")
        add("Open Latest Weekly Recap", #selector(show), "week")
        add("Open Notes Folder", #selector(show), "folder")
        menu.addItem(.separator())
        if s.paused { add("Resume Recording", #selector(run), ["resume"]) } else {
            add("Pause for 1 Hour", #selector(run), ["pause", "--for", "60"])
            add("Pause Until I Resume", #selector(run), ["pause"])
        }
        menu.addItem(.separator())
        let cat = FileManager.default.fileExists(atPath: agent("cat"))
        add("Desktop Cat", #selector(run), ["cat", cat ? "off" : "on"])
        menu.items.last?.state = cat ? .on : .off
        add("Hide This Icon", #selector(hide))
    }

    func agent(_ name: String) -> String { NSHomeDirectory() + "/Library/LaunchAgents/\(labels).\(name).plist" }

    func start(_ program: String, _ arguments: [String]) {
        let p = Process(); p.executableURL = URL(fileURLWithPath: program); p.arguments = arguments
        p.currentDirectoryURL = URL(fileURLWithPath: root)
        p.environment = ProcessInfo.processInfo.environment.merging(["PYTHONPATH": root, "DAYPAW_LABEL": labels]) { $1 }
        p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
        p.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.look() } }
        try? p.run()
        running = p
    }

    @objc func run(_ sender: NSMenuItem) {
        guard let words = sender.representedObject as? [String] else { return }
        start(python, ["-m", "daypaw", "--data-dir", data.path] + words)
    }

    /// The background job shows notes: macOS has allowed it, not this icon, to read their folder.
    @objc func show(_ sender: NSMenuItem) {
        guard let what = sender.representedObject as? String else { return }
        try? what.write(to: data.appendingPathComponent("open.txt"), atomically: true, encoding: .utf8)
        start("/bin/launchctl", ["kickstart", "gui/\(getuid())/\(labels).open"])
        busy?.invalidate()
        item?.button?.appearsDisabled = true  // dimmed until it has opened: the job removes open.txt
        let since = Date()
        let timer = Timer(timeInterval: 0.2, repeats: true) { [weak self] t in
            guard let self else { return t.invalidate() }
            if Date().timeIntervalSince(since) > 60 || !FileManager.default.fileExists(atPath: data.appendingPathComponent("open.txt").path) {
                t.invalidate(); item?.button?.appearsDisabled = false
            }
        }
        busy = timer; RunLoop.main.add(timer, forMode: .common)
    }

    @objc func fix() { NSWorkspace.shared.open(data.appendingPathComponent("setup.command")) }

    @objc func hide() {
        let alert = NSAlert()
        alert.messageText = "Hide the DayPaw icon?"
        alert.informativeText = "DayPaw keeps recording. To bring the icon back, run this in Terminal:\n\ndaypaw menu on"
        alert.addButton(withTitle: "Hide Icon"); alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        FileManager.default.createFile(atPath: data.appendingPathComponent("menu-off").path, contents: nil)
        try? FileManager.default.removeItem(atPath: agent("menu"))
        exit(0)
    }
}

func snapshot(_ file: String) {
    let s: CGFloat = 8, w = 18 * CGFloat(Face.allCases.count) + 24, h: CGFloat = 26
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(w * s), pixelsHigh: Int(h * s), bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    rep.size = NSSize(width: w, height: h)
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    NSColor.white.setFill(); NSRect(x: 0, y: 0, width: w, height: h).fill()
    for (i, face) in Face.allCases.enumerated() { icon(face).draw(in: NSRect(x: 6 + CGFloat(i) * 24, y: 4, width: 18, height: 18)) }
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: file))
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
if let file = option("--snapshot") { snapshot(file); exit(0) }
guard let python = option("--python"), let root = option("--root"), let data = option("--data") else {
    print("usage: menu --python <path> --root <folder> --data <folder> [--labels <prefix>]"); exit(2)
}
let cat = MenuCat(python: python, root: root, data: URL(fileURLWithPath: data), labels: option("--labels") ?? "com.daypaw")
if CommandLine.arguments.contains("--print") {
    let menu = NSMenu(); cat.fill(menu)
    for i in menu.items { print(i.isSeparatorItem ? "---" : "\(i.state == .on ? "✓ " : "")\(i.title)\(i.isEnabled ? "" : "  (info)")") }
    exit(0)
}
if let title = option("--press") {
    let menu = NSMenu(); cat.fill(menu)
    guard let i = menu.items.firstIndex(where: { $0.title == title && $0.isEnabled }) else { print("no such item"); exit(1) }
    menu.performActionForItem(at: i)
    cat.running?.waitUntilExit()
    exit(cat.running?.terminationStatus ?? 0)
}
app.delegate = cat
app.run()
