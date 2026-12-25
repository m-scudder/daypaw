// The DayPaw cat: strolls in at the bottom right of the screen when the recorder logs something new.
// It reads only two values from status.json (a counter and "recorded"), never the activity itself.
// It never takes focus or clicks, so it can't be logged as the active app. No network code.
//
// cat --status <status.json> --every <seconds>     run in the background
// cat --snapshot <file.png>                        draw a contact sheet and quit (for checking the art)
import AppKit

let size = NSSize(width: 330, height: 130)
let walkIn = 2.2, walkOut = 8.0, end = 10.2       // seconds into a visit
let seat: CGFloat = 235                           // where the cat sits, from the window's left edge

func rgb(_ hex: Int) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1)
}
let ink = rgb(0x4A2E1F), fur = rgb(0xF0A04B), shade = rgb(0xD07F2E), cream = rgb(0xFFF0DA), pink = rgb(0xEE8E86)

func p(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x, y: y) }
func oval(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) -> NSBezierPath { NSBezierPath(ovalIn: NSRect(x: x - w / 2, y: y - h / 2, width: w, height: h)) }
func paint(_ path: NSBezierPath, _ color: NSColor, line: CGFloat = 2) {
    color.setFill(); path.fill()
    if line > 0 { ink.setStroke(); path.lineWidth = line; path.lineJoinStyle = .round; path.stroke() }
}
func stroke(_ path: NSBezierPath, _ color: NSColor, _ width: CGFloat) {
    path.lineCapStyle = .round; path.lineJoinStyle = .round; path.lineWidth = width; color.setStroke(); path.stroke()
}
/// A limb or tail: an outlined, rounded stroke.
func limb(_ from: NSPoint, _ c1: NSPoint, _ c2: NSPoint, _ to: NSPoint, _ width: CGFloat, _ color: NSColor) {
    let b = NSBezierPath(); b.move(to: from); b.curve(to: to, controlPoint1: c1, controlPoint2: c2)
    stroke(b, ink, width + 4); stroke(b, color, width)
}
func curve(_ from: NSPoint, _ c1: NSPoint, _ c2: NSPoint, _ to: NSPoint, _ color: NSColor, _ width: CGFloat) {
    let b = NSBezierPath(); b.move(to: from); b.curve(to: to, controlPoint1: c1, controlPoint2: c2); stroke(b, color, width)
}

func head(_ x: CGFloat, _ y: CGFloat, blink: Bool, look: CGFloat) {
    for s: CGFloat in [-1, 1] {
        let ear = NSBezierPath(); ear.move(to: p(x + s * 24, y + 8)); ear.line(to: p(x + s * 21, y + 33)); ear.line(to: p(x + s * 5, y + 19)); ear.close()
        paint(ear, fur)
        let inner = NSBezierPath(); inner.move(to: p(x + s * 19.5, y + 14)); inner.line(to: p(x + s * 18.5, y + 26)); inner.line(to: p(x + s * 10, y + 18)); inner.close()
        paint(inner, pink, line: 0)
    }
    paint(oval(x, y, 56, 44), fur)
    for dx: CGFloat in [-6, 0, 6] { curve(p(x + dx, y + 19), p(x + dx, y + 17), p(x + dx, y + 14), p(x + dx * 0.8, y + (dx == 0 ? 10 : 12)), shade, 3) }
    paint(oval(x + look, y - 9, 25, 16), cream, line: 0)
    for s: CGFloat in [-1, 1] {
        let ex = x + s * 12.5 + look, ey = y + 1
        if blink { curve(p(ex - 4, ey), p(ex - 2, ey - 3), p(ex + 2, ey - 3), p(ex + 4, ey), ink, 2.2) } else {
            paint(oval(ex, ey, 7.5, 10), ink, line: 0); paint(oval(ex + 1.4, ey + 2.4, 2.6, 2.6), .white, line: 0)
        }
        for d: CGFloat in [0, 5] { curve(p(x + s * 17 + look, y - 7 - d * 0.6), p(x + s * 24, y - 6 - d), p(x + s * 29, y - 5 - d), p(x + s * 34, y - 4 - d * 1.5), ink, 1.2) }
        curve(p(x + look, y - 9), p(x + look + s, y - 13), p(x + look + s * 5, y - 13), p(x + look + s * 6, y - 10), ink, 1.6)
    }
    let nose = NSBezierPath(); nose.move(to: p(x + look - 3.5, y - 5)); nose.line(to: p(x + look + 3.5, y - 5)); nose.line(to: p(x + look, y - 9)); nose.close()
    stroke(nose, pink, 1.5); paint(nose, pink, line: 0)
}

/// Facing left; the caller mirrors it to walk right.
func walking(_ t: Double) {
    let step = t * 9, bob = CGFloat(abs(sin(step))) * 2.5
    let sway = CGFloat(sin(t * 5)) * 6
    limb(p(34, 36 + bob), p(52, 34 + bob), p(56, 56), p(48 + sway, 74), 8, fur)
    func leg(_ x: CGFloat, _ phase: Double, _ color: NSColor) {
        let swing = CGFloat(sin(step + phase)) * 8, lift = max(0, CGFloat(cos(step + phase))) * 5
        limb(p(x, 28 + bob), p(x, 18), p(x - swing * 0.6, 12 + lift), p(x - swing, 6 + lift), 9, color)
    }
    leg(-16, .pi, shade); leg(30, 0, shade)
    paint(NSBezierPath(roundedRect: NSRect(x: -36, y: 21 + bob, width: 78, height: 35), xRadius: 17, yRadius: 17), fur)
    for x: CGFloat in [2, 13, 24] { curve(p(x, 54 + bob), p(x + 1, 50 + bob), p(x + 1, 47 + bob), p(x, 43 + bob), shade, 4) }
    leg(-25, 0, fur); leg(21, .pi, fur)
    head(-38, 57 + bob, blink: false, look: -5)
}

func sitting(_ t: Double) {
    let sway = CGFloat(sin(t * 2.6)) * 7, breath = CGFloat(sin(t * 2.2)) * 0.8
    limb(p(18, 9), p(40, 2), p(52, 14), p(44 + sway, 36), 8, fur)
    let body = NSBezierPath(); body.move(to: p(-27, 4)); body.curve(to: p(-15, 50 + breath), controlPoint1: p(-32, 22), controlPoint2: p(-22, 40))
    body.line(to: p(15, 50 + breath)); body.curve(to: p(27, 4), controlPoint1: p(22, 40), controlPoint2: p(32, 22)); body.close()
    paint(body, fur); paint(oval(0, 25, 25, 34), cream, line: 0)
    for s: CGFloat in [-1, 1] { for y: CGFloat in [18, 26] { curve(p(s * 26, y), p(s * 23, y), p(s * 21, y - 1), p(s * 19, y - 2), shade, 3.5) } }
    paint(oval(11, 5, 19, 11), cream)
    let waving = t > 0.7 && t < 3.1
    if waving { limb(p(-17, 36), p(-28, 34), p(-37, 42), p(-37 + CGFloat(sin(t * 11)) * 4, 57), 9, fur) } else { paint(oval(-11, 5, 19, 11), cream) }
    head(0, 65 + breath, blink: t.truncatingRemainder(dividingBy: 2.7) > 2.52, look: 0)
}

func bubble(_ alpha: Double) {
    guard let c = NSGraphicsContext.current?.cgContext, alpha > 0 else { return }
    c.saveGState(); c.setAlpha(CGFloat(alpha)); c.beginTransparencyLayer(auxiliaryInfo: nil)
    let box = NSRect(x: 76, y: 78 + 4 * alpha, width: 100, height: 34), y = box.minY
    let shape = NSBezierPath(roundedRect: box, xRadius: 15, yRadius: 15)
    let tip = NSBezierPath(); tip.move(to: p(box.maxX - 5, y + 20)); tip.line(to: p(box.maxX + 10, y + 7)); tip.line(to: p(box.maxX - 9, y + 7)); tip.close()
    for b in [shape, tip] { b.lineWidth = 4; b.lineJoinStyle = .round; ink.setStroke(); b.stroke() }
    for b in [shape, tip] { NSColor.white.setFill(); b.fill() }
    let px = box.minX + 20, py = y + 14
    paint(oval(px, py, 11, 9), shade, line: 0)
    for (dx, dy) in [(-7.0, 5.0), (-2.6, 9.0), (2.6, 9.0), (7.0, 5.0)] { paint(oval(px + dx, py + dy, 4, 5), shade, line: 0) }
    NSAttributedString(string: "Logged", attributes: [.font: NSFont.systemFont(ofSize: 15, weight: .semibold), .foregroundColor: ink]).draw(at: p(box.minX + 35, y + 8))
    c.endTransparencyLayer(); c.restoreGState()
}

func ramp(_ t: Double, _ from: Double, _ to: Double) -> Double { let x = min(1, max(0, (t - from) / (to - from))); return x * x * (3 - 2 * x) }

/// One frame of a visit. With Reduce Motion on, the cat fades in already sitting.
func scene(_ t: Double, still: Bool) {
    guard let c = NSGraphicsContext.current?.cgContext else { return }
    let away = size.width + 65
    c.saveGState()
    if still {
        c.setAlpha(CGFloat(min(ramp(t, 0, 0.6), 1 - ramp(t, end - 0.8, end)))); c.beginTransparencyLayer(auxiliaryInfo: nil)
        c.translateBy(x: seat, y: 4); sitting(0); c.endTransparencyLayer()
    } else if t < walkIn {
        c.translateBy(x: away + (seat - away) * CGFloat(t / walkIn), y: 4); walking(t)
    } else if t < walkOut {
        c.translateBy(x: seat, y: 4); sitting(t - walkIn)
    } else {
        c.translateBy(x: seat + (away - seat) * CGFloat((t - walkOut) / (end - walkOut)), y: 4); c.scaleBy(x: -1, y: 1); walking(t)
    }
    c.restoreGState()
    bubble(min(ramp(t, walkIn + 0.5, walkIn + 0.8), 1 - ramp(t, walkOut - 0.7, walkOut - 0.3)))
}

final class CatView: NSView {
    var t = 0.0, still = false
    override func draw(_ dirty: NSRect) { scene(t, still: still) }
}

final class Cat: NSObject, NSApplicationDelegate {
    let status: URL, every: Double
    let view = CatView(frame: NSRect(origin: .zero, size: size))
    lazy var panel: NSPanel = {
        let w = NSPanel(contentRect: view.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        w.isOpaque = false; w.backgroundColor = .clear; w.hasShadow = false; w.ignoresMouseEvents = true
        w.level = .statusBar; w.hidesOnDeactivate = false; w.isReleasedWhenClosed = false
        w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        w.sharingType = .none  // asks screen sharing and screenshots to leave the cat out
        w.contentView = view
        return w
    }()
    var frames: Timer?, lastVisit = -Double.infinity, seen: Int?, signal: DispatchSourceSignal?

    init(status: URL, every: Double) { self.status = status; self.every = every }

    func applicationDidFinishLaunching(_ n: Notification) {
        Foundation.signal(SIGUSR1, SIG_IGN)  // `daypaw cat now`
        signal = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
        signal?.setEventHandler { [weak self] in self?.visit() }
        signal?.resume()
        let poll = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.look() }
        poll.tolerance = 0.5; RunLoop.main.add(poll, forMode: .common)
        look(); visit()  // says hello when it starts
    }

    func look() {
        guard let data = try? Data(contentsOf: status), let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let count = s["activities_logged"] as? Int else { return }
        defer { seen = count }
        guard let before = seen, count > before, s["last_result"] as? String == "recorded" else { return }
        if ProcessInfo.processInfo.systemUptime - lastVisit >= every { visit() }
    }

    func visit() {
        guard frames == nil else { return }
        let mouse = NSEvent.mouseLocation
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(mouse) }) ?? NSScreen.main else { return }
        let area = screen.visibleFrame, start = ProcessInfo.processInfo.systemUptime
        lastVisit = start
        view.still = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        view.t = 0; view.needsDisplay = true
        panel.setFrameOrigin(NSPoint(x: area.maxX - size.width, y: area.minY))
        panel.orderFrontRegardless()
        let timer = Timer(timeInterval: 1.0 / 30, repeats: true) { [weak self] timer in
            guard let self else { return }
            view.t = ProcessInfo.processInfo.systemUptime - start; view.needsDisplay = true
            if view.t >= end { timer.invalidate(); frames = nil; panel.orderOut(nil) }
        }
        frames = timer; RunLoop.main.add(timer, forMode: .common)
    }
}

func snapshot(_ file: String) {
    let times = [0.9, 1.3, 2.4, 3.6, 4.9, 6.3, 8.6, 9.2], cols = 2, rows = 4, s: CGFloat = 2
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * s) * cols, pixelsHigh: Int(size.height * s) * rows, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let c = NSGraphicsContext.current!.cgContext; c.scaleBy(x: s, y: s)
    for (i, t) in times.enumerated() {
        let cell = NSRect(x: CGFloat(i % cols) * size.width, y: CGFloat(rows - 1 - i / cols) * size.height, width: size.width, height: size.height)
        c.saveGState(); (i % 4 < 2 ? rgb(0xE9EEF2) : rgb(0x23272E)).setFill(); cell.fill(); c.clip(to: cell); c.translateBy(x: cell.minX, y: cell.minY)
        scene(t, still: false); c.restoreGState()
    }
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: file))
}

func option(_ name: String) -> String? {
    let a = CommandLine.arguments; guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }; return a[i + 1]
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
if let file = option("--snapshot") { snapshot(file); exit(0) }
guard let status = option("--status") else { print("usage: cat --status <status.json> [--every <seconds>]"); exit(2) }
let cat = Cat(status: URL(fileURLWithPath: status), every: Double(option("--every") ?? "") ?? 120)
app.delegate = cat
app.run()
