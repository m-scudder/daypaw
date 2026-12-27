// The DayPaw cat. It lives at the bottom right of the screen and visits when:
//   something new is logged   it waves
//   you worked too long       it stretches
//   you are idle or paused    it naps until you are back (not during films and calls)
//   something is broken       it looks worried and says what
// It reads only counters, times and problem flags from DayPaw's status files, never the activity itself.
// It never takes focus or clicks, so it can't be logged as the active app. No network code.
//
// cat --status <status.json> --sync <accivelle.json> --every <s> --stretch <s>     run in the background
// cat --snapshot <file.png>                       draw a contact sheet and quit (for checking the art)
import AppKit
import IOKit.pwr_mgt

let size = NSSize(width: 400, height: 130)
let seat: CGFloat = 305          // where the cat sits, from the window's left edge
let walk = 2.2, wake = 1.8       // seconds to walk in or out, and to stretch after a nap

enum Mood: Equatable {
    case logged, stretch, nap, worried(String)
    /// Seconds between arriving and leaving. A nap ends when you are back.
    var stay: Double? { switch self { case .logged: 5.8; case .stretch: 8; case .worried: 10; case .nap: nil } }
}
enum Face { case normal, closed, worried }

func rgb(_ hex: Int) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1)
}
let ink = rgb(0x4A2E1F), fur = rgb(0xF0A04B), shade = rgb(0xD07F2E), cream = rgb(0xFFF0DA), pink = rgb(0xEE8E86), tear = rgb(0x7EC4EE)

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

func head(_ x: CGFloat, _ y: CGFloat, _ face: Face, look: CGFloat = 0) {
    let droop: CGFloat = face == .worried ? 1 : 0
    for s: CGFloat in [-1, 1] {
        let ear = NSBezierPath(); ear.move(to: p(x + s * 24, y + 8)); ear.line(to: p(x + s * (21 + 12 * droop), y + 33 - 9 * droop)); ear.line(to: p(x + s * 5, y + 19)); ear.close()
        paint(ear, fur)
        let inner = NSBezierPath(); inner.move(to: p(x + s * 19.5, y + 14)); inner.line(to: p(x + s * (18.5 + 8 * droop), y + 26 - 6 * droop)); inner.line(to: p(x + s * 10, y + 18)); inner.close()
        paint(inner, pink, line: 0)
    }
    paint(oval(x, y, 56, 44), fur)
    for dx: CGFloat in [-6, 0, 6] { curve(p(x + dx, y + 19), p(x + dx, y + 17), p(x + dx, y + 14), p(x + dx * 0.8, y + (dx == 0 ? 10 : 12)), shade, 3) }
    paint(oval(x + look, y - 9, 25, 16), cream, line: 0)
    for s: CGFloat in [-1, 1] {
        let ex = x + s * 12.5 + look, ey = y + 1
        if face == .closed { curve(p(ex - 4, ey), p(ex - 2, ey - 3), p(ex + 2, ey - 3), p(ex + 4, ey), ink, 2.2) } else {
            if face == .worried { curve(p(ex - s * 5, ey + 11), p(ex - s * 2, ey + 10), p(ex + s * 2, ey + 8), p(ex + s * 5, ey + 6), ink, 2) }
            paint(oval(ex, ey, 7.5, 10), ink, line: 0); paint(oval(ex + 1.4, ey + 2.4, 2.6, 2.6), .white, line: 0)
        }
        for d: CGFloat in [0, 5] { curve(p(x + s * 17 + look, y - 7 - d * 0.6), p(x + s * 24, y - 6 - d), p(x + s * 29, y - 5 - d), p(x + s * 34, y - 4 - d * 1.5), ink, 1.2) }
        if face == .worried { curve(p(x + look, y - 11), p(x + look + s * 2, y - 11), p(x + look + s * 4, y - 12), p(x + look + s * 5, y - 14.5), ink, 1.6) }
        else { curve(p(x + look, y - 9), p(x + look + s, y - 13), p(x + look + s * 5, y - 13), p(x + look + s * 6, y - 10), ink, 1.6) }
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
    head(-38, 57 + bob, .normal, look: -5)
}

func sitting(_ t: Double, waves: Bool = false, worried: Bool = false) {
    let sway = CGFloat(sin(t * 2.6)) * 7, breath = CGFloat(sin(t * 2.2)) * 0.8
    limb(p(18, 9), p(40, 2), p(52, 14), p(44 + sway, 36), 8, fur)
    let body = NSBezierPath(); body.move(to: p(-27, 4)); body.curve(to: p(-15, 50 + breath), controlPoint1: p(-32, 22), controlPoint2: p(-22, 40))
    body.line(to: p(15, 50 + breath)); body.curve(to: p(27, 4), controlPoint1: p(22, 40), controlPoint2: p(32, 22)); body.close()
    paint(body, fur); paint(oval(0, 25, 25, 34), cream, line: 0)
    for s: CGFloat in [-1, 1] { for y: CGFloat in [18, 26] { curve(p(s * 26, y), p(s * 23, y), p(s * 21, y - 1), p(s * 19, y - 2), shade, 3.5) } }
    paint(oval(11, 5, 19, 11), cream)
    let waving = waves && t > 0.7 && t < 3.1
    if waving { limb(p(-17, 36), p(-28, 34), p(-37, 42), p(-37 + CGFloat(sin(t * 11)) * 4, 57), 9, fur) } else { paint(oval(-11, 5, 19, 11), cream) }
    let glance = worried ? CGFloat(sin(t * 1.8)) * 3 : 0
    head(0, 65 + breath, t.truncatingRemainder(dividingBy: 2.7) > 2.52 ? .closed : worried ? .worried : .normal, look: glance)
    if worried {
        let y = 80 - CGFloat((t * 0.6).truncatingRemainder(dividingBy: 1)) * 12
        let drop = NSBezierPath(); drop.move(to: p(31, y + 9)); drop.curve(to: p(31, y - 4), controlPoint1: p(37, y + 1), controlPoint2: p(36, y - 4))
        drop.curve(to: p(31, y + 9), controlPoint1: p(26, y - 4), controlPoint2: p(25, y + 1)); paint(drop, tear, line: 1.5)
    }
}

/// A long, low stretch: front paws forward, rump up. `reach` goes from 0 to 1.
func stretching(_ t: Double, _ reach: CGFloat) {
    let sway = CGFloat(sin(t * 3)) * 5, low = 18 * reach
    limb(p(34, 42), p(50, 48), p(52, 64), p(44 + sway, 80), 8, fur)
    limb(p(22, 34), p(24, 24), p(20, 14), p(22, 6), 9, shade)
    limb(p(-20, 34 - low), p(-30, 24 - low * 0.8), p(-38 - 8 * reach, 8), p(-34 - 34 * reach, 6), 9, shade)
    limb(p(26, 42), p(10, 42), p(-8, 40 - low), p(-20, 39 - low), 31, fur)
    for (x, y) in [(CGFloat(4), 55 - low * 0.4), (CGFloat(14), 57 - low * 0.15), (CGFloat(24), CGFloat(58))] { curve(p(x, y), p(x + 1, y - 4), p(x + 1, y - 7), p(x, y - 10), shade, 4) }
    limb(p(32, 36), p(36, 26), p(30, 14), p(33, 6), 10, fur)
    limb(p(-16, 32 - low), p(-28, 22 - low * 0.7), p(-40 - 10 * reach, 6), p(-42 - 34 * reach, 6), 9, fur)
    head(-36, 57 - 21 * reach, reach > 0.4 ? .closed : .normal, look: -5)
}

func napping(_ t: Double) {
    let breath = CGFloat(sin(t * 1.5)) * 1.3
    paint(oval(4, 23 + breath / 2, 88, 42 + breath), fur)
    for x: CGFloat in [6, 18, 30] { curve(p(x, 42 + breath), p(x + 2, 38), p(x + 2, 35), p(x + 1, 31), shade, 4) }
    head(-24, 25 + breath * 0.4, .closed)
    limb(p(44, 18), p(46, 2), p(14, 3), p(-6, 7), 8, fur)
    for i in 0..<3 {
        let k = CGFloat((t * 0.28 + Double(i) / 3).truncatingRemainder(dividingBy: 1)), w = 5 + 4 * k, a = sin(k * .pi)
        let x = -50 - 14 * k + sin(k * 7) * 4, y = 50 + 42 * k
        let z = NSBezierPath(); z.move(to: p(x, y + w)); z.line(to: p(x + w, y + w)); z.line(to: p(x, y)); z.line(to: p(x + w, y))
        stroke(z, NSColor.white.withAlphaComponent(a), 5); stroke(z, ink.withAlphaComponent(a), 2.2)
    }
}

/// The tail points at the cat; the bubble grows to the left. A second line is smaller.
func bubble(_ words: String, _ alpha: Double, paw: Bool) {
    guard let c = NSGraphicsContext.current?.cgContext, alpha > 0 else { return }
    let lines = words.split(separator: "\n").enumerated().map { i, l in
        NSAttributedString(string: String(l), attributes: [.font: i == 0 ? NSFont.systemFont(ofSize: 15, weight: .semibold) : NSFont.systemFont(ofSize: 11.5, weight: .medium), .foregroundColor: ink])
    }
    let left: CGFloat = paw ? 35 : 14, height: CGFloat = lines.count > 1 ? 44 : 34, width = left + ceil(lines.map { $0.size().width }.max() ?? 0) + 14
    c.saveGState(); c.setAlpha(CGFloat(alpha)); c.beginTransparencyLayer(auxiliaryInfo: nil)
    let box = NSRect(x: seat - 59 - width, y: 74 + 4 * alpha, width: width, height: height), y = box.minY
    let shape = NSBezierPath(roundedRect: box, xRadius: 15, yRadius: 15)
    let tip = NSBezierPath(); tip.move(to: p(box.maxX - 5, y + 20)); tip.line(to: p(box.maxX + 10, y + 7)); tip.line(to: p(box.maxX - 9, y + 7)); tip.close()
    for b in [shape, tip] { b.lineWidth = 4; b.lineJoinStyle = .round; ink.setStroke(); b.stroke() }
    for b in [shape, tip] { NSColor.white.setFill(); b.fill() }
    if paw {
        let px = box.minX + 20, py = y + 14
        paint(oval(px, py, 11, 9), shade, line: 0)
        for (dx, dy) in [(-7.0, 5.0), (-2.6, 9.0), (2.6, 9.0), (7.0, 5.0)] { paint(oval(px + dx, py + dy, 4, 5), shade, line: 0) }
    }
    if lines.count > 1 { lines[0].draw(at: p(box.minX + left, y + 20)); lines[1].draw(at: p(box.minX + left, y + 6)) } else { lines[0].draw(at: p(box.minX + left, y + 8)) }
    c.endTransparencyLayer(); c.restoreGState()
}

func ramp(_ t: Double, _ from: Double, _ to: Double) -> Double { let x = min(1, max(0, (t - from) / (to - from))); return x * x * (3 - 2 * x) }

/// One frame: `t` seconds into a visit that starts leaving at `leave` (nil while napping).
/// With Reduce Motion on, the cat fades in and out in a still pose.
func scene(_ mood: Mood, _ t: Double, leave: Double?, still: Bool) {
    guard let c = NSGraphicsContext.current?.cgContext else { return }
    let away = size.width + 65, rise = mood == .nap ? wake : 0, out = leave.map { t - $0 - rise } ?? -1
    c.saveGState()
    if still {
        c.setAlpha(CGFloat(min(ramp(t, 0, 0.6), 1 - ramp(out, 0, 0.6)))); c.beginTransparencyLayer(auxiliaryInfo: nil)
        c.translateBy(x: seat, y: 4)
        switch mood { case .nap: napping(1); case .stretch: stretching(0, 1); case .worried: sitting(0, worried: true); case .logged: sitting(0) }
        c.endTransparencyLayer()
    } else if t < walk {
        c.translateBy(x: away + (seat - away) * CGFloat(t / walk), y: 4); walking(t)
    } else if out >= 0 {
        c.translateBy(x: seat + (away - seat) * CGFloat(out / walk), y: 4); c.scaleBy(x: -1, y: 1); walking(t)
    } else {
        let a = t - walk
        c.translateBy(x: seat, y: 4)
        switch mood {
        case .logged: sitting(a, waves: true)
        case .worried: sitting(a, worried: true)
        case .stretch: stretching(a, CGFloat(min(ramp(a, 0.2, 1.2), 1 - ramp(a, 7.3, 8))))
        case .nap: if let leave, t > leave { stretching(a, CGFloat(sin(min(1, (t - leave) / wake) * .pi))) } else { napping(a) }
        }
    }
    c.restoreGState()
    guard let leave else { return }
    let from = walk + (mood == .stretch ? 1.1 : 0.5), shown = min(ramp(t, from, from + 0.3), 1 - ramp(t, leave - 0.7, leave - 0.3))
    switch mood {
    case .logged: bubble("Logged", shown, paw: true)
    case .stretch: bubble("Time to stretch!", shown, paw: true)
    case .worried(let what): bubble(what + "\nRun: daypaw status", shown, paw: false)
    case .nap: break
    }
}

final class CatView: NSView {
    var mood = Mood.logged, t = 0.0, leave: Double?, still = false
    override func draw(_ dirty: NSRect) { scene(mood, t, leave: leave, still: still) }
}

func readJSON(_ url: URL) -> [String: Any]? {
    (try? Data(contentsOf: url)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
}
/// A film or a call is keeping the display awake, so nobody wants a cat sleeping on it.
func displayHeldAwake() -> Bool {
    var found: Unmanaged<CFDictionary>?
    guard IOPMCopyAssertionsStatus(&found) == kIOReturnSuccess, let all = found?.takeRetainedValue() as? [String: Int] else { return false }
    return (all[kIOPMAssertPreventUserIdleDisplaySleep as String] ?? 0) > 0
}

final class Cat: NSObject, NSApplicationDelegate {
    let status: URL, sync: URL?, every: Double, stretchAfter: Double, patience: Double, again = 3600.0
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
    var frames: Timer?, started = 0.0, signals: [DispatchSourceSignal] = [], demo: [Mood] = [], demoNap = false
    var lastVisit = -Double.infinity, seen: Int?
    var stretchOf = 0.0, stretchAt = 0.0                                    // which working stretch, and when it was last mentioned
    var trouble: (what: String, since: Double, told: Double)?

    init(status: URL, sync: URL?, every: Double, stretchAfter: Double, patience: Double) {
        self.status = status; self.sync = sync; self.every = every; self.stretchAfter = stretchAfter; self.patience = patience
    }
    let binary = CommandLine.arguments[0]
    lazy var born = Cat.stamp(binary)
    var missing = 0
    static func stamp(_ path: String) -> UInt64? { (try? FileManager.default.attributesOfItem(atPath: (path as NSString).resolvingSymlinksInPath))?[.systemFileNumber] as? UInt64 }
    var now: Double { ProcessInfo.processInfo.systemUptime }  // stands still while the Mac sleeps

    func applicationDidFinishLaunching(_ n: Notification) {
        _ = born
        on(SIGUSR1) { $0.visit(.logged) }                                    // daypaw cat now
        on(SIGUSR2) { $0.demo = [.logged, .stretch, .nap, .worried("Not recording")]; $0.next() }  // daypaw cat demo
        let poll = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.look() }
        poll.tolerance = 0.5; RunLoop.main.add(poll, forMode: .common)
        let screens = NSWorkspace.shared.notificationCenter
        screens.addObserver(forName: NSWorkspace.screensDidSleepNotification, object: nil, queue: .main) { [weak self] _ in self?.frames?.invalidate(); self?.frames = nil }
        screens.addObserver(forName: NSWorkspace.screensDidWakeNotification, object: nil, queue: .main) { [weak self] _ in if let self, panel.isVisible { animate() } }
        look(); if !panel.isVisible { visit(.logged) }  // says hello when it starts
    }
    func on(_ number: Int32, _ act: @escaping (Cat) -> Void) {
        Foundation.signal(number, SIG_IGN)
        let s = DispatchSource.makeSignalSource(signal: number, queue: .main)
        s.setEventHandler { [weak self] in if let self { act(self) } }
        s.resume(); signals.append(s)
    }

    /// What needs the owner, in a few words, or nil.
    func problem(_ s: [String: Any]) -> String? {
        let result = s["last_result"] as? String
        if Date().timeIntervalSince1970 - (s["last_tick_utc"] as? Double ?? 0) > 60 { return "Not recording" }
        if result == "config-error" { return "Settings file is broken" }
        if result == "adapter-error" { return "Can't see your windows" }
        if let p = s["problems"] as? [String], !p.isEmpty { return "Permission missing" }
        if let sync, let a = readJSON(sync), a["connected"] as? Bool == true, a["needs_you"] as? Bool == true { return "Accivelle sync stopped" }
        return nil
    }

    func look() {
        if let file = Cat.stamp(binary) { missing = 0; if file != born { exit(1) } }  // updated: launchd starts the new one
        else { missing += 1; if missing > 30 { exit(0) } }  // removed
        guard let s = readJSON(status) else { return }
        let count = s["activities_logged"] as? Int, before = seen, result = s["last_result"] as? String
        seen = count
        let asleep = result == "paused" || (result == "recorded" && s["state"] as? String == "idle")
        let what = problem(s)
        if what != trouble?.what { trouble = what.map { ($0, now, -.infinity) } }

        if view.mood == .nap, panel.isVisible, !demoNap {
            if !asleep || what == "Not recording" || displayHeldAwake() { getUp() }
            return
        }
        guard !panel.isVisible, demo.isEmpty else { return }
        if let t = trouble, now - t.since >= patience, now - t.told >= again { trouble?.told = now; return visit(.worried(t.what)) }
        if asleep { if !displayHeldAwake() { visit(.nap) }; return }
        if stretchAfter > 0, s["state"] as? String == "active", let since = s["working_since"] as? Double {
            if since != stretchOf { stretchOf = since; stretchAt = -.infinity }
            if Date().timeIntervalSince1970 - since >= stretchAfter, now - stretchAt >= again { stretchAt = now; return visit(.stretch) }
        }
        if let before, let count, count > before, result == "recorded", now - lastVisit >= every { visit(.logged) }
    }

    func next() {
        guard !demo.isEmpty, !panel.isVisible else { return }
        let mood = demo.removeFirst(); demoNap = mood == .nap
        visit(mood)
        if demoNap { DispatchQueue.main.asyncAfter(deadline: .now() + 9) { [weak self] in self?.demoNap = false; self?.getUp() } }
    }

    func visit(_ mood: Mood) {
        guard !panel.isVisible else { return }
        let mouse = NSEvent.mouseLocation
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(mouse) }) ?? NSScreen.main else { return }
        print("visit", mood); fflush(stdout)
        started = now; lastVisit = now
        view.mood = mood; view.t = 0; view.leave = mood.stay.map { walk + $0 }
        view.still = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        view.needsDisplay = true
        panel.setFrameOrigin(NSPoint(x: screen.visibleFrame.maxX - size.width, y: screen.visibleFrame.minY))
        panel.orderFrontRegardless()
        animate()
    }

    func getUp() {
        guard view.mood == .nap, view.leave == nil, panel.isVisible else { return }
        view.leave = max(now - started, walk); animate()
    }

    /// 30 frames a second while moving, 8 while asleep.
    func animate() {
        frames?.invalidate()
        let calm = view.mood == .nap && view.leave == nil && now - started > walk
        let timer = Timer(timeInterval: calm ? 1.0 / 8 : 1.0 / 30, repeats: true) { [weak self] _ in self?.frame(calm) }
        frames = timer; RunLoop.main.add(timer, forMode: .common)
    }
    func frame(_ calm: Bool) {
        view.t = now - started; view.needsDisplay = true
        if let leave = view.leave {
            if view.t >= leave + walk + (view.mood == .nap ? wake : 0) { frames?.invalidate(); frames = nil; panel.orderOut(nil); next() }
        } else if !calm, view.t > walk { animate() }
    }
}

func snapshot(_ file: String) {
    let shots: [(Mood, Double, Double?)] = [(.logged, 1.3, 8), (.logged, 3.9, 8), (.stretch, 2.9, 10.2), (.stretch, 4.6, 10.2), (.nap, 5, nil), (.nap, 7.4, nil),
        (.nap, 8.7, 8), (.worried("Permission missing"), 4.2, 12), (.worried("Accivelle sync stopped"), 5.6, 12), (.logged, 8.9, 8)]
    let cols = 2, rows = (shots.count + 1) / 2, s: CGFloat = 2
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * s) * cols, pixelsHigh: Int(size.height * s) * rows, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let c = NSGraphicsContext.current!.cgContext; c.scaleBy(x: s, y: s)
    for (i, shot) in shots.enumerated() {
        let cell = NSRect(x: CGFloat(i % cols) * size.width, y: CGFloat(rows - 1 - i / cols) * size.height, width: size.width, height: size.height)
        c.saveGState(); (i % 4 < 2 ? rgb(0xE9EEF2) : rgb(0x23272E)).setFill(); cell.fill(); c.clip(to: cell); c.translateBy(x: cell.minX, y: cell.minY)
        scene(shot.0, shot.1, leave: shot.2, still: false); c.restoreGState()
    }
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: file))
}

func option(_ name: String) -> String? {
    let a = CommandLine.arguments; guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }; return a[i + 1]
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
if let file = option("--snapshot") { snapshot(file); exit(0) }
guard let status = option("--status") else { print("usage: cat --status <status.json> [--sync <accivelle.json>] [--every <s>] [--stretch <s>]"); exit(2) }
func seconds(_ name: String, _ normal: Double) -> Double { option(name).flatMap(Double.init) ?? normal }
let cat = Cat(status: URL(fileURLWithPath: status), sync: option("--sync").map { URL(fileURLWithPath: $0) }, every: seconds("--every", 120),
              stretchAfter: seconds("--stretch", 5400), patience: seconds("--patience", 60))
app.delegate = cat
app.run()
