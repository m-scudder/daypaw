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
let seat: CGFloat = 280          // where the cat sits, from the window's left edge
let walk = 2.4, wake = 1.8       // seconds to walk in, and to stretch after a nap

enum Mood: Equatable {
    case logged, stretch, nap, worried(String)
    /// Seconds between arriving and leaving. A nap ends when you are back.
    var stay: Double? { switch self { case .logged: 5.8; case .stretch: 8; case .worried: 10; case .nap: nil } }
}
// -- the cat ---------------------------------------------------------------------------------
// The same cat as on the website, ported from website/public/cat.js: a small skeleton whose paws
// stay where they land. Units are points. The ground is y = 0, up is negative, drawn facing right.
// Change its looks in both files.

func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x, y: y) }
func rgb(_ hex: Int, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: alpha)
}
let ink = rgb(0x2B160D), fur = rgb(0xEE8420), dark = rgb(0xC4600D), farFur = rgb(0xCD6C14), cream = rgb(0xFFF0DC)
let tau = CGFloat.pi * 2
func rad(_ d: CGFloat) -> CGFloat { d * .pi / 180 }
func cl(_ v: CGFloat, _ a: CGFloat = 0, _ b: CGFloat = 1) -> CGFloat { max(a, min(b, v)) }
func mix(_ a: CGFloat, _ b: CGFloat, _ t: CGFloat) -> CGFloat { a + (b - a) * t }
func ss(_ a: CGFloat, _ b: CGFloat, _ v: CGFloat) -> CGFloat { let v = cl((v - a) / (b - a)); return v * v * (3 - 2 * v) }
func frac(_ v: CGFloat) -> CGFloat { v - floor(v) }

/// Hip, shoulder, arch of the back, head and its tilt, four paws (near/far, hind/front), flat hind
/// foot, tail angle and curl, ears back, eyes open, sleep.
struct Pose {
    var v: [CGFloat]
    init(_ v: CGFloat...) { self.v = v }
    var hx: CGFloat { v[0] }; var hy: CGFloat { v[1] }; var sx: CGFloat { v[2] }; var sy: CGFloat { v[3] }
    var ar: CGFloat { v[4] }; var x: CGFloat { v[5] }; var y: CGFloat { v[6] }; var r: CGFloat { v[7] }
    var nhx: CGFloat { v[8] }; var nhy: CGFloat { v[9] }; var fhx: CGFloat { v[10] }; var fhy: CGFloat { v[11] }
    var nfx: CGFloat { v[12] }; var nfy: CGFloat { v[13] }; var ffx: CGFloat { v[14] }; var ffy: CGFloat { v[15] }
    var lay: CGFloat { v[16] }; var ta: CGFloat { v[17] }; var tc: CGFloat { v[18] }; var e: CGFloat { v[19] }
    var o: CGFloat { v[20] }; var z: CGFloat { v[21] }

    static let stand = Pose(-27, -45, 25, -44, 2, 47, -67, 2, -30, 0, -22, 0, 24, 0, 31, 0, 0, 212, 8, 0, 1, 0)
    static let sit = Pose(-15, -18, 9, -42, 5, 21, -72, 0, 5, 0, 9, 0, 17, 0, 23, 0, 1, 168, -3, 0, 1, 0)
    static let wave = Pose(-15, -18, 7, -43, 4, 18, -74, -6, 5, 0, 9, 0, 42, -56, 19, 0, 1, 172, 5, 0, 1, 0)
    static let stretch = Pose(-24, -47, 17, -19, -5, 37, -32, -16, -28, 0, -21, 0, 47, 0, 54, 0, 0, 236, 8, 0.35, 0.08, 0)
    static let worry = Pose(-23, -35, 20, -29, 5, 42, -36, 8, -24, 0, -17, 0, 23, 0, 30, 0, 0.25, 172, 2, 1, 1.25, 0)
    static let sleep = Pose(-15, -15, 10, -14, 6, 25, -14, 16, 3, 0, 6, 0, 29, 0, 24, 0, 1, 22, 0, 0.15, 0, 1)
}
struct Foot { var x: CGFloat, y: CGFloat, k: CGFloat, up: CGFloat }
enum Act { case wave, stretch, worry, sleep }

extension CGMutablePath {
    func disc(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat) {
        move(to: p(x + r, y)); addArc(center: p(x, y), radius: r, startAngle: 0, endAngle: tau, clockwise: false)
    }
    func limb(_ a: CGPoint, _ r1: CGFloat, _ b: CGPoint, _ r2: CGFloat) {
        let an = atan2(b.y - a.y, b.x - a.x), s = sin(an), k = cos(an)
        disc(a.x, a.y, r1); disc(b.x, b.y, r2)
        move(to: p(a.x + s * r1, a.y - k * r1)); addLine(to: p(b.x + s * r2, b.y - k * r2))
        addLine(to: p(b.x - s * r2, b.y + k * r2)); addLine(to: p(a.x - s * r1, a.y + k * r1)); closeSubpath()
    }
    func oval(_ x: CGFloat, _ y: CGFloat, _ rx: CGFloat, _ ry: CGFloat, _ turn: CGFloat = 0, from: CGFloat = 0, to: CGFloat = tau) {
        let m = CGAffineTransform(translationX: x, y: y).rotated(by: turn).scaledBy(x: rx, y: ry)
        move(to: p(cos(from), sin(from)), transform: m)
        addArc(center: .zero, radius: 1, startAngle: from, endAngle: to, clockwise: false, transform: m)
    }
}
func oval(_ x: CGFloat, _ y: CGFloat, _ rx: CGFloat, _ ry: CGFloat, _ turn: CGFloat = 0) -> CGPath { let q = CGMutablePath(); q.oval(x, y, rx, ry, turn); return q }
/// Lines and curves: each piece is a start, an optional control point and an end.
func strokes(_ pieces: [CGPoint]...) -> CGPath {
    let q = CGMutablePath()
    for s in pieces { q.move(to: s[0]); if s.count == 3 { q.addQuadCurve(to: s[2], control: s[1]) } else { s.dropFirst().forEach { q.addLine(to: $0) } } }
    return q
}

final class Puss {
    let c: () -> CGContext = { NSGraphicsContext.current!.cgContext }
    var cur = Pose.stand, x: CGFloat, target: CGFloat, act: Act?, look: CGFloat = 0
    private(set) var moving = false
    private var t: CGFloat = 0, v: CGFloat = 0, dir: CGFloat = -1, face: CGFloat = -1, ph: CGFloat = 0, gal: CGFloat = 0, mw: CGFloat = 0
    private var still: CGFloat = 0, blink: CGFloat = 3, flick: CGFloat = 4

    init(at x: CGFloat) { self.x = x; target = x }

    /// A still picture of one pose, for Reduce Motion.
    func hold(_ pose: Pose) { cur = pose; mw = 0; x = target }

    func move(_ dt: CGFloat) {
        t += dt
        let d = target - x, far = abs(d)
        moving = far > (moving ? 1.5 : 22)
        let up = ss(-26, -40, cur.hy)  // it has to get up before it can go
        let want: CGFloat = moving ? (d < 0 ? -1 : 1) * cl(far * 2.4, 46, 115) * up : 0, acc = 1500 * dt
        v += cl(want - v, -acc * 1.6, acc)
        if moving || abs(v) > 1 { x += v * dt; if !moving { v *= 0.7 } }
        if moving { dir = d < 0 ? -1 : 1 }
        let sp = abs(v)
        func e(_ k: CGFloat) -> CGFloat { 1 - exp(-dt * k) }
        face += (dir - face) * e(14); gal += (ss(190, 430, sp) - gal) * e(7); mw += ((moving && sp > 8 ? 1 : 0) - mw) * e(moving ? 10 : 8)
        ph = frac(ph + sp * dt / mix(50, 156, gal))
        still = moving ? 0 : still + dt
        let to: Pose
        if moving || target != x && far > 22 { to = .stand } else {
            switch act { case .wave: to = .wave; case .stretch: to = .stretch; case .worry: to = .worry; case .sleep: to = .sleep; case nil: to = still > 0.3 ? .sit : .stand }
        }
        let ke = e(moving ? 11 : act == .sleep ? 3.4 : 6)
        for i in cur.v.indices { cur.v[i] += (to.v[i] - cur.v[i]) * ke }
        blink -= dt; if blink < -0.16 { blink = .random(in: 2...6) }
        flick -= dt; if flick < -0.28 { flick = .random(in: 2.5...7.5) }
    }

    private func fill(_ q: CGPath, _ color: CGColor) { let c = c(); c.addPath(q); c.setFillColor(color); c.fillPath() }
    private func line(_ q: CGPath, _ color: CGColor, _ width: CGFloat, round: Bool = false) {
        let c = c(); c.addPath(q); c.setStrokeColor(color); c.setLineWidth(width); c.setLineCap(round ? .round : .butt); c.strokePath()
    }
    private func within(_ q: CGPath? = nil, _ draw: () -> Void) { let c = c(); c.saveGState(); if let q { c.addPath(q); c.clip() }; draw(); c.restoreGState() }

    private func joint(_ a: CGPoint, _ b: CGPoint, _ l1: CGFloat, _ l2: CGFloat, _ bend: CGFloat) -> CGPoint {
        let dx = b.x - a.x, dy = b.y - a.y, d = cl(hypot(dx, dy), abs(l1 - l2) + 0.5, l1 + l2 - 0.3)
        let an = atan2(dy, dx) + bend * acos(cl((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1))
        return p(a.x + cos(an) * l1, min(-6.5, a.y + sin(an) * l1))
    }
    private func paw(_ x: CGFloat, _ y: CGFloat, _ tilt: CGFloat, _ far: Bool) {
        within {
            c().translateBy(x: x, y: y); c().rotate(by: tilt)
            fill(oval(1.5, -3.1, 6.6, 3.5), far ? rgb(0xE6CFAE) : cream)
            if !far { line(strokes([p(4.2, -4.4), p(4.8, -1.6)], [p(6.3, -4), p(6.7, -1.8)]), rgb(0x2B160D, 0.33), 0.8) }
        }
    }
    /// Where a paw is during a stride: planted while it carries weight, lifted while it swings.
    private func step(_ off: CGFloat, _ home: CGFloat, _ stride: CGFloat, _ duty: CGFloat, _ lift: CGFloat) -> Foot {
        let q = frac(ph - off), a = stride * duty / 2
        if q < duty { let k = q / duty; return Foot(x: home + mix(a, -a, k), y: 0, k: 1 - 2 * k, up: 0) }
        let s = (q - duty) / (1 - duty), e = s * s * (3 - 2 * s)
        return Foot(x: home + mix(-a, a, e), y: -lift * sin(.pi * pow(s, 0.8)), k: -1 + 2 * e, up: sin(.pi * s))
    }
    private func hind(_ hip: CGPoint, _ f: Foot, _ lay: CGFloat, _ far: Bool) {
        let a = rad(mix(mix(24, 24 + f.k * 24, mw) + f.up * 34, 84, lay)), hock = p(f.x - sin(a) * 16, f.y - cos(a) * 16 - 2)
        let knee = joint(hip, hock, 23, 24, -1), q = CGMutablePath()
        q.limb(hip, mix(12.5, 14.5, lay), knee, 8); q.limb(knee, 7.6, hock, 4); q.limb(hock, 4, p(f.x - 1, f.y - 3.4), 3.5)
        fill(q, far ? farFur : fur); paw(f.x, f.y, f.up * 0.9, far)
        if !far { within(q) { for k: CGFloat in [0.45, 0.85] {
            let m = p(mix(hip.x, knee.x, k), mix(hip.y, knee.y, k))
            line(strokes([p(m.x - 15, m.y - 1), p(m.x - 9, m.y + 3), p(m.x - 3, m.y + 1)]), dark, 3, round: true)
        } } }
    }
    private func fore(_ sh: CGPoint, _ f: Foot, _ far: Bool, _ wag: CGFloat) {
        let b = rad(mix(12 + f.k * 10 * mw, -46, f.up)), wrist = p(f.x - sin(b) * 9, f.y - cos(b) * 9 - 1)
        let el = joint(sh, wrist, 21, 21, 1), q = CGMutablePath()
        q.limb(sh, 9.5, el, 6.2); q.limb(el, 6, wrist, 4.1); q.limb(wrist, 4.1, p(f.x, f.y - 3.4), 3.6)
        fill(q, far ? farFur : fur); paw(f.x, f.y, f.up * 0.8 + wag, far)
        if !far { within(q) { for k: CGFloat in [0.3, 0.62] {
            let m = p(mix(el.x, wrist.x, k), mix(el.y, wrist.y, k))
            line(strokes([p(m.x - 8, m.y), p(m.x - 0.5, m.y + 1)]), dark, 2.4)
        } } }
    }
    private func tail(_ base: CGPoint, front: Bool) {
        let n = 15, l: CGFloat = 4.5, amp = mix(5, 3, gal) * (1 - cur.z)
        var pts = [base], a = cur.ta - 24 * gal * mw
        for i in 0..<n {
            let w = CGFloat(i) / CGFloat(n)
            var wave = sin(t * mix(1.7, 7, mw) - CGFloat(i) * 0.42) * amp * w * 2.2
            if i > 10 { wave += sin(t * 5.3) * 6 * (1 - mw) * (1 - cur.z) * ss(0.4, 0.8, sin(t * 0.7)) }
            a += cur.tc * mix(1, w * 2, 0.5) * (1 - 0.55 * gal * mw)
            let q = pts[i], an = rad(a + wave * 3)
            var next = p(q.x + cos(an) * l, q.y + sin(an) * l)
            if next.y > -3.2 { next = p(q.x + (cos(an) < 0 ? -l : l), -3.2) }
            pts.append(next)
        }
        let puff = 1 + 0.7 * ss(0.6, 1, cur.e), q = CGMutablePath(), rings = CGMutablePath()
        func r(_ i: Int) -> CGFloat { mix(4.7, 3.5, CGFloat(i) / CGFloat(n)) * puff }
        for i in 0..<n { q.limb(pts[i], r(i), pts[i + 1], r(i + 1)) }
        fill(q, front ? fur : rgb(0xE27A1A))
        rings.limb(pts[n - 2], 3.75 * puff, pts[n], 3.45 * puff)
        for i in [4, 7, 10] { rings.limb(pts[i], r(i), p(mix(pts[i].x, pts[i + 1].x, 0.45), mix(pts[i].y, pts[i + 1].y, 0.45)), r(i)) }
        fill(rings, dark)
    }
    private func ear(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ far: Bool) {
        let twitch = flick < 0 ? sin(-flick * 34) * 0.22 : 0
        within {
            c().translateBy(x: x, y: y); c().rotate(by: r - cur.e * (far ? 0.75 : 0.95) + (far ? 0 : twitch))
            let q = CGMutablePath(); q.move(to: p(-6.6, 3)); q.addQuadCurve(to: p(0.6, -13.4), control: p(-5.2, -8)); q.addQuadCurve(to: p(6.4, 3), control: p(5.6, -7)); q.closeSubpath()
            fill(q, far ? farFur : fur)
            if !far {
                let i = CGMutablePath(); i.move(to: p(-2.8, 1.5)); i.addQuadCurve(to: p(1, -9.4), control: p(-1.8, -6)); i.addQuadCurve(to: p(4, 1.5), control: p(3.6, -5)); i.closeSubpath()
                fill(i, rgb(0xF0A58B))
            }
        }
    }
    private func eye(_ ex: CGFloat, _ ey: CGFloat, _ rx: CGFloat) {
        let o = cur.o * (blink < 0 ? min(1, abs(blink + 0.08) / 0.08) : 1)
        if o < 0.22 { return line(strokes([p(ex - rx, ey), p(ex, ey + 2.6), p(ex + rx, ey - 0.3)]), ink, 1.5) }
        let ry = 3.7 * min(1.15, o), shape = oval(ex, ey, rx, ry, 0.12)
        fill(shape, rgb(0xCFDC72))
        within(shape) {
            fill(oval(ex + look * rx * 0.3 + 0.3, ey, mix(0.42, 0.8, ss(1, 1.25, cur.o)) * rx, ry * 0.92), ink)
            fill(oval(ex + 1, ey - 1.3, 0.85, 0.85), rgb(0xFFFFFF))
        }
        let lid = CGMutablePath(); lid.oval(ex, ey, rx, ry, 0.12, from: .pi * 1.02, to: .pi * 1.98); line(lid, ink, 1.15)
    }
    private func head(_ hx: CGFloat, _ hy: CGFloat, _ tilt: CGFloat) {
        within {
            c().translateBy(x: hx, y: hy); c().rotate(by: tilt)
            ear(6.4, -9.2, 0.34, true)
            let q = CGMutablePath(); q.oval(0, 0, 14.2, 12.6); q.oval(8.6, 3.4, 8.8, 7.4, 0.1)
            fill(q, fur); ear(-4.6, -9.4, -0.22, false)
            within(q) {
                fill(oval(12.4, 6.6, 7.6, 5.7, 0.12), cream)
                line(strokes([p(-1.5, -13), p(0.3, -7.2)], [p(3, -13), p(3.8, -8)], [p(7.2, -12), p(7, -8.4)],
                             [p(-14, -0.5), p(-9, 1.4), p(-5.4, 0.6)], [p(-13, 5.4), p(-8, 6.6), p(-4.4, 4.8)]), dark, 2.3, round: true)
            }
            eye(12.2, -2.6, 2); eye(5.2, -2.2, 3.5)
            let nose = CGMutablePath(); nose.move(to: p(14.2, 1.5)); nose.addLine(to: p(18, 1.3)); nose.addQuadCurve(to: p(16.3, 4.1), control: p(17.6, 3.8)); nose.closeSubpath()
            fill(nose, rgb(0xD9685C))
            let mouth = CGMutablePath(); mouth.move(to: p(16.3, 4.1)); mouth.addLine(to: p(16, 5.7)); mouth.addQuadCurve(to: p(10.8, 6.7), control: p(13.6, 8.3))
            line(mouth, ink, 1)
            if act == .stretch, cur.o < 0.4 { fill(oval(14.4, 8, 2.8, 3.4, 0.2), rgb(0x7A2A2A)); fill(oval(14, 9.6, 1.9, 1.5, 0.2), rgb(0xE97F86)) }  // a yawn
            for k: CGFloat in [-1, 0.6, 2.2] { line(strokes([p(11, 5 + k), p(4, 5.4 + k * 2), p(-4, 5 + k * 3.8 + cur.e * 3)]), rgb(0x2B160D, 0.55), 0.7) }
            for k: CGFloat in [-1, 1] { line(strokes([p(17, 5.4 + k), p(24, 4.8 + k * 3)]), rgb(0x2B160D, 0.55), 0.7) }
        }
    }

    /// Draws at the current origin, in a space where y grows downwards.
    func draw() {
        let c = c()
        let sq = abs(face) < 0.16 ? 0.16 * (face < 0 ? -1 : 1) : face, stride = mix(50, 156, gal), duty = mix(0.64, 0.36, gal)
        let g = cos(tau * ph) * gal * mw, lift = mix(7, 15, gal), breath = sin(t * mix(2.4, 1.5, cur.z))
        c.saveGState()
        fill(oval(0, 1, mix(44, 36, cur.lay), 3.6), rgb(0x2B160D, 0.18)); c.scaleBy(x: sq, y: 1)
        // In a gallop the back folds as the hind paws reach forward and opens as they push off.
        let bob = mw * mix(sin(tau * 2 * ph) * 1.1, -sin(tau * (ph - 0.08)) * 4.5 - 2, gal), rock = sin(tau * (ph + 0.1)) * 5 * gal * mw
        let hip = p(cur.hx + g * 7, cur.hy + bob + rock), sh = p(cur.sx - g * 6 + 3 * gal, cur.sy + bob - rock - breath * 0.35), ar = cur.ar + g * 10
        func foot(_ off: CGFloat, _ hx: CGFloat, _ px: CGFloat, _ py: CGFloat) -> Foot {
            let q = step(off, hx, stride, duty, lift)
            return Foot(x: mix(px, q.x, mw), y: min(0, mix(py, q.y, mw)), k: q.k, up: q.up * mw)
        }
        let nh = foot(0, -27, cur.nhx, cur.nhy), fh = foot(mix(0.5, 0.12, gal), -25, cur.fhx, cur.fhy)
        var nf = foot(mix(0.25, 0.46, gal), 25, cur.nfx, cur.nfy), wag: CGFloat = 0
        let ff = foot(mix(0.75, 0.6, gal), 27, cur.ffx, cur.ffy)
        if act == .wave, !moving { nf.x += sin(t * 9) * 4 * (1 - mw); wag = -1.2 }
        let hd = p(cur.x + 4 * gal * mw, cur.y + 7 * gal * mw + bob * 0.35 + breath * 0.4)
        // Spine: circles from rump to neck make one smooth body.
        func at(_ k: CGFloat) -> CGPoint { p(mix(hip.x, sh.x, k), mix(hip.y, sh.y, k) - sin(.pi * k) * ar) }
        func girth(_ k: CGFloat) -> CGFloat {
            let r = k < 0.4 ? mix(14.6, 13.2, ss(0, 0.4, k)) : k < 0.8 ? mix(13.2, 15.8, ss(0.4, 0.8, k)) : mix(15.8, 13.6, ss(0.8, 1, k))
            return r + breath * 0.35 * sin(.pi * k) + cur.z * 1.4
        }
        let body = CGMutablePath()
        for i in 0...26 { let k = CGFloat(i) / 26, q = at(k); body.disc(q.x, q.y, girth(k)) }
        for i in 0...12 { let k = CGFloat(i) / 12; body.disc(mix(sh.x, hd.x - 3, k), mix(sh.y - 2, hd.y + 3, k), mix(13.2, 10, k)) }
        if cur.z < 0.5 { tail(p(hip.x - 10, hip.y - 6 + cur.lay * 11), front: false) }
        hind(p(hip.x + 3, hip.y + 1), fh, cur.lay, true); fore(p(sh.x + 3, sh.y + 4), ff, true, 0)
        within(body) {
            let gr = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: [rgb(0xF6993A), fur, rgb(0xDD7415)] as CFArray, locations: [0, 0.45, 1])!
            c.drawLinearGradient(gr, start: p(0, min(hip.y, sh.y) - 17), end: p(0, max(hip.y, sh.y) + 15), options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
            fill(oval(sh.x + mix(10, 13, cur.lay), sh.y + 6, 6.5, 13, mix(-0.5, 0.1, cur.lay)), rgb(0xFFE3C2))
            for i in 0..<7 {
                let k = 0.04 + CGFloat(i) * 0.145, q = at(k), z = at(k + 0.02), r = girth(k), odd = i % 2 == 1
                within {
                    c.translateBy(x: q.x, y: q.y); c.rotate(by: atan2(z.y - q.y, z.x - q.x))
                    line(strokes([p(1, -r - 2), p(-3.6, -r * 0.35), p(odd ? -1 : -2, r * (odd ? 0.02 : 0.3))]), dark, 3.1, round: true)
                }
            }
        }
        hind(hip, nh, cur.lay, false); fore(p(sh.x - 1, sh.y + 4), nf, false, wag)
        head(hd.x, hd.y, rad(cur.r + 6 * gal * mw))
        if cur.z >= 0.5 { tail(p(hip.x - 9, -7), front: true) }
        c.restoreGState()
    }
}

// -- one visit -------------------------------------------------------------------------------

/// The tail points at the cat; the bubble grows to the left. A second line is smaller.
func bubble(_ words: String, _ alpha: Double, paw: Bool) {
    guard let c = NSGraphicsContext.current?.cgContext, alpha > 0 else { return }
    let lines = words.split(separator: "\n").enumerated().map { i, l in
        NSAttributedString(string: String(l), attributes: [.font: i == 0 ? NSFont.systemFont(ofSize: 15, weight: .semibold) : NSFont.systemFont(ofSize: 11.5, weight: .medium), .foregroundColor: NSColor(cgColor: ink)!])
    }
    let left: CGFloat = paw ? 35 : 14, height: CGFloat = lines.count > 1 ? 44 : 34, width = left + ceil(lines.map { $0.size().width }.max() ?? 0) + 14
    c.saveGState(); c.setAlpha(CGFloat(alpha)); c.beginTransparencyLayer(auxiliaryInfo: nil)
    let box = NSRect(x: seat - 59 - width, y: 74 + 4 * alpha, width: width, height: height), y = box.minY
    let shape = NSBezierPath(roundedRect: box, xRadius: 15, yRadius: 15)
    let tip = NSBezierPath(); tip.move(to: p(box.maxX - 5, y + 20)); tip.line(to: p(box.maxX + 10, y + 7)); tip.line(to: p(box.maxX - 9, y + 7)); tip.close()
    for b in [shape, tip] { b.lineWidth = 4; b.lineJoinStyle = .round; NSColor(cgColor: ink)!.setStroke(); b.stroke() }
    for b in [shape, tip] { NSColor.white.setFill(); b.fill() }
    if paw {
        let px = box.minX + 20, py = y + 14
        NSColor(cgColor: dark)!.setFill(); NSBezierPath(ovalIn: NSRect(x: px - 5.5, y: py - 4.5, width: 11, height: 9)).fill()
        for (dx, dy) in [(-7.0, 5.0), (-2.6, 9.0), (2.6, 9.0), (7.0, 5.0)] { NSBezierPath(ovalIn: NSRect(x: px + dx - 2, y: py + dy - 2.5, width: 4, height: 5)).fill() }
    }
    if lines.count > 1 { lines[0].draw(at: p(box.minX + left, y + 20)); lines[1].draw(at: p(box.minX + left, y + 6)) } else { lines[0].draw(at: p(box.minX + left, y + 8)) }
    c.endTransparencyLayer(); c.restoreGState()
}

func ramp(_ t: Double, _ from: Double, _ to: Double) -> Double { let x = min(1, max(0, (t - from) / (to - from))); return x * x * (3 - 2 * x) }

/// The Z's that float up from a sleeping cat.
func snores(_ t: Double, _ alpha: CGFloat) {
    for i in 0..<3 {
        let k = CGFloat((t * 0.28 + Double(i) / 3).truncatingRemainder(dividingBy: 1)), w = 5 + 4 * k, a = sin(k * .pi) * alpha
        let x = seat - 52 - 14 * k + sin(k * 7) * 4, y = 34 + 42 * k
        let z = NSBezierPath(); z.move(to: p(x, y + w)); z.line(to: p(x + w, y + w)); z.line(to: p(x, y)); z.line(to: p(x + w, y))
        z.lineCapStyle = .round; z.lineJoinStyle = .round
        z.lineWidth = 5; NSColor.white.withAlphaComponent(a).setStroke(); z.stroke()
        z.lineWidth = 2.2; NSColor(cgColor: ink)!.withAlphaComponent(a).setStroke(); z.stroke()
    }
}

/// The cat walks in from the right, does its thing, and walks out again after `leave` (nil while napping).
/// With Reduce Motion on, it fades in and out in a still pose.
final class CatView: NSView {
    let mood: Mood, still: Bool, away = size.width + 100
    var leave: Double?
    private(set) var t = 0.0, arrived: Double?
    private let puss: Puss

    init(_ mood: Mood, still: Bool) {
        self.mood = mood; self.still = still; leave = mood.stay.map { walk + $0 }
        puss = Puss(at: still ? seat : away)
        super.init(frame: NSRect(origin: .zero, size: size))
        if still {
            arrived = 0
            switch mood { case .logged: puss.hold(.sit); case .stretch: puss.hold(.stretch); case .worried: puss.hold(.worry); case .nap: puss.hold(.sleep) }
        }
    }
    required init?(coder: NSCoder) { nil }

    /// Frames a second: smooth while walking, fewer in place, few while asleep.
    var pace: Double { asleep ? 8 : still || arrived.map { t > $0 + 0.5 } ?? false && leave.map { t < $0 } ?? true ? 30 : 60 }
    private var asleep: Bool { mood == .nap && leave == nil && arrived.map { t > $0 + 3 } ?? false }
    var gone: Bool { leave.map { still ? t > $0 + 0.6 : t > $0 && puss.x > away - 3 } ?? false }

    func advance(to now: Double) {
        while !still, t < now - 0.0001 {
            let dt = min(0.04, now - t); t += dt
            step(); puss.move(CGFloat(dt))
            if arrived == nil, abs(puss.x - seat) < 2 { arrived = t }
        }
        t = max(t, now)
    }
    private func step() {
        if let leave, t >= leave {
            let waking = mood == .nap && t < leave + wake
            puss.act = waking ? .stretch : nil; puss.target = waking ? puss.x : away
            return
        }
        puss.target = seat
        guard let arrived else { return }
        let a = t - arrived
        switch mood {
        case .logged: puss.act = a > 0.2 && a < 2.8 ? .wave : nil
        case .stretch: puss.act = a > 0.6 && a < 5.2 ? .stretch : nil
        case .worried: puss.act = .worry; puss.look = CGFloat(sin(a * 1.8))
        case .nap: puss.act = .sleep
        }
    }

    override func draw(_ dirty: NSRect) {
        guard let c = NSGraphicsContext.current?.cgContext else { return }
        c.saveGState()
        if still { c.setAlpha(CGFloat(min(ramp(t, 0, 0.6), 1 - (leave.map { ramp(t, $0, $0 + 0.6) } ?? 0)))); c.beginTransparencyLayer(auxiliaryInfo: nil) }
        c.translateBy(x: puss.x, y: 5); c.scaleBy(x: 1, y: -1); puss.draw()
        if still { c.endTransparencyLayer() }
        c.restoreGState()
        guard let arrived else { return }
        if mood == .nap { return leave == nil && !still ? snores(t, CGFloat(ramp(t, arrived + 1.2, arrived + 2.2))) : () }
        guard let leave else { return }
        let from = arrived + (mood == .stretch ? 0.9 : 0.3), shown = min(ramp(t, from, from + 0.3), 1 - ramp(t, leave - 0.7, leave - 0.3))
        switch mood {
        case .logged: bubble("Logged", shown, paw: true)
        case .stretch: bubble("Time to stretch!", shown, paw: true)
        case .worried(let what): bubble(what + "\nRun: daypaw status", shown, paw: false)
        case .nap: break
        }
    }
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
    var view = CatView(.logged, still: false)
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
        view = CatView(mood, still: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
        panel.contentView = view
        panel.setFrameOrigin(NSPoint(x: screen.visibleFrame.maxX - size.width, y: screen.visibleFrame.minY))
        panel.orderFrontRegardless()
        animate()
    }

    func getUp() {
        guard view.mood == .nap, view.leave == nil, panel.isVisible else { return }
        view.leave = max(now - started, (view.arrived ?? walk) + 0.5); animate()
    }

    func animate() {
        frames?.invalidate()
        let pace = view.pace
        let timer = Timer(timeInterval: 1 / pace, repeats: true) { [weak self] _ in self?.frame(pace) }
        frames = timer; RunLoop.main.add(timer, forMode: .common)
    }
    func frame(_ pace: Double) {
        view.advance(to: now - started); view.needsDisplay = true
        if view.gone { frames?.invalidate(); frames = nil; panel.orderOut(nil); next() } else if pace != view.pace { animate() }
    }
}

func snapshot(_ file: String) {
    let shots: [(Mood, Double, Double?)] = [(.logged, 1.2, nil), (.logged, 4.2, nil), (.stretch, 5.5, nil), (.logged, 6, nil), (.nap, 7, nil), (.nap, 9.4, nil),
        (.nap, 8.6, 8), (.worried("Permission missing"), 5, nil), (.worried("Accivelle sync stopped"), 6, nil), (.logged, 9.6, nil),
        (.logged, 1.5, nil), (.nap, 1.5, nil)]  // the last row as with Reduce Motion
    let cols = 2, rows = (shots.count + 1) / 2, s: CGFloat = 2
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * s) * cols, pixelsHigh: Int(size.height * s) * rows, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let c = NSGraphicsContext.current!.cgContext; c.scaleBy(x: s, y: s)
    for (i, shot) in shots.enumerated() {
        let cell = NSRect(x: CGFloat(i % cols) * size.width, y: CGFloat(rows - 1 - i / cols) * size.height, width: size.width, height: size.height)
        c.saveGState(); NSColor(cgColor: i % 4 < 2 ? rgb(0xE9EEF2) : rgb(0x23272E))!.setFill(); cell.fill(); c.clip(to: cell); c.translateBy(x: cell.minX, y: cell.minY)
        let v = CatView(shot.0, still: i >= 10); if let leave = shot.2 { v.leave = leave }
        v.advance(to: shot.1); v.draw(v.bounds); c.restoreGState()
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
