// Two sample windows for the DayPaw recording: some pretend work, and a plain reader that shows
// the real note DayPaw wrote. Usage: Windows <note.md>
import SwiftUI

let noteFile = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
func flag(_ name: String) -> Bool { FileManager.default.fileExists(atPath: "/tmp/daypaw-demo-" + name) }

let code = """
// Crumb Bakery: cake orders

const CUTOFF = 18            // 6 pm, the day before

function canOrder(pickup, now) {
  const last = new Date(pickup)
  last.setDate(last.getDate() - 1)
  last.setHours(CUTOFF, 0, 0, 0)
  return now < last
}

function total(cakes) {
  const sum = cakes.reduce((t, c) => t + c.price, 0)
  return Math.round(sum)     // nearest rupee
}
"""

struct Work: View {
    @State private var typed = 210
    let tick = Timer.publish(every: 0.045, on: .main, in: .common).autoconnect()
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(String(code.prefix(typed)) + "▏")
                .font(.system(size: 21, design: .monospaced)).lineSpacing(6)
                .foregroundColor(Color(red: 0.86, green: 0.91, blue: 0.97))
            Spacer(minLength: 0)
        }
        .padding(28)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Color(red: 0.07, green: 0.12, blue: 0.2))
        .onReceive(tick) { _ in if flag("go"), typed < code.count { typed += 1 } }
    }
}

struct Line: Identifiable { let id: Int; let kind: Int; let text: String }

/// The note without its properties at the top and the folded details at the end.
func lines() -> [Line] {
    let raw = (try? String(contentsOfFile: noteFile, encoding: .utf8)) ?? "# No note"
    var out: [Line] = [], front = 0
    for l in raw.components(separatedBy: "\n") {
        if front < 2, l == "---" { front += 1; continue }
        if front == 1 { continue }
        if l.hasPrefix("## Details") { break }
        if l.isEmpty { continue }
        var kind = 4, text = l
        for (mark, k) in [("### ", 2), ("## ", 1), ("# ", 0), ("- ", 3)] where l.hasPrefix(mark) {
            kind = k; text = String(l.dropFirst(mark.count)); break
        }
        out.append(Line(id: out.count, kind: kind, text: text))
    }
    return out
}
func inline(_ s: String) -> AttributedString { (try? AttributedString(markdown: s)) ?? AttributedString(s) }

struct Row: View {
    let line: Line
    var body: some View {
        switch line.kind {
        case 0: Text(inline(line.text)).font(.system(size: 34, weight: .bold))
        case 1: Text(inline(line.text)).font(.system(size: 25, weight: .bold)).padding(.top, 10)
        case 2: Text(inline(line.text)).font(.system(size: 20, weight: .semibold)).padding(.top, 4)
        case 3: HStack(alignment: .firstTextBaseline, spacing: 10) { Text("•"); Text(inline(line.text)) }.font(.system(size: 18))
        default: Text(inline(line.text)).font(.system(size: 18))
        }
    }
}

struct Reader: View {
    let all = lines()
    @State private var up: CGFloat = 0
    let tick = Timer.publish(every: 0.1, on: .main, in: .common).autoconnect()
    var body: some View {
        GeometryReader { g in
            VStack(alignment: .leading, spacing: 9) { ForEach(all) { Row(line: $0) } }
                .padding(.horizontal, 34).padding(.vertical, 24)
                .frame(width: g.size.width, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .offset(y: -up)
        }
        .foregroundColor(Color(red: 0.05, green: 0.16, blue: 0.3))
        .background(Color.white)
        .clipped()
        .onReceive(tick) { _ in if flag("scroll"), up == 0 { withAnimation(.easeInOut(duration: 2.4)) { up = 360 } } }
    }
}

@main
struct Main {
    @MainActor static func window(_ title: String, _ r: NSRect, _ view: NSView) -> NSWindow {
        let w = NSWindow(contentRect: r, styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = title; w.contentView = view; w.setFrame(r, display: true); w.isReleasedWhenClosed = false
        return w
    }
    @MainActor static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        // Everything sits in the bottom right 1200 x 750 points: that is where the cat lives, and what the clip keeps.
        let v = NSScreen.main!.frame
        let work = window("orders.js", NSRect(x: v.maxX - 1160, y: 96, width: 1120, height: 620), NSHostingView(rootView: Work()))
        let note = window((noteFile as NSString).lastPathComponent, NSRect(x: v.maxX - 1120, y: 60, width: 760, height: 672), NSHostingView(rootView: Reader()))
        work.makeKeyAndOrderFront(nil)
        Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { t in
            if flag("note") { t.invalidate(); MainActor.assumeIsolated { note.makeKeyAndOrderFront(nil) } }
        }
        app.activate(ignoringOtherApps: true)
        app.run()
    }
}
