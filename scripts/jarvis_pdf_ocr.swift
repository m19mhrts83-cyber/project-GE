// 画像だけの PDF（国税庁の路線価図・評価倍率表など）の文字を、Mac に入っている文字読み取り（Vision）で読む。
// AI も有料の API も使わない。通信もしない。Mac 専用（114 の定時は Mac の launchd で動く）。
//
// 使い方:
//   jarvis_pdf_ocr <PDF> <ページ番号(0〜)> <倍率> [--tile <1辺の画素> <ずらす画素>] [--rect x,y,w,h ...]
//     倍率      … PDF の 1pt を何画素にするか（路線価図は 10、倍率表は 3.4 くらい）
//     --tile    … ページをタイルに切って読む（細かい地図向け）
//     --rect    … ページの中の四角（0〜1・左上が原点）だけを切り出して読む（表の1マス向け。4倍に拡大して読む）
//   どちらも無ければページ全体を1回で読む。
// 出力: 1行ごとに JSON {"r":四角の番号(-1=ページ/タイル),"t":文字,"c":確からしさ,"x","y","w","h"}（ページに対する 0〜1・左上が原点）
// 最初の1行は {"page_count":N,"w":幅pt,"h":高さpt}
import AppKit
import Foundation
import PDFKit
import Vision

func fail(_ msg: String, _ code: Int32) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(code)
}

func emit(_ d: [String: Any]) {
    if let j = try? JSONSerialization.data(withJSONObject: d, options: [.sortedKeys]), let s = String(data: j, encoding: .utf8) {
        print(s)
    }
}

func recognize(_ cg: CGImage) -> [(String, Float, CGRect)] {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["ja-JP", "en-US"]
    req.usesLanguageCorrection = false
    do { try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req]) } catch { return [] }
    var out: [(String, Float, CGRect)] = []
    for o in req.results ?? [] {
        guard let c = o.topCandidates(1).first else { continue }
        let b = o.boundingBox  // 左下が原点
        out.append((c.string, c.confidence, CGRect(x: b.minX, y: 1 - b.maxY, width: b.width, height: b.height)))
    }
    return out
}

func scaled(_ cg: CGImage, by k: CGFloat, pad: Int) -> CGImage? {
    let w = Int(CGFloat(cg.width) * k) + pad * 2, h = Int(CGFloat(cg.height) * k) + pad * 2
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
    ctx.setFillColor(gray: 1, alpha: 1)
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    ctx.interpolationQuality = .high
    ctx.draw(cg, in: CGRect(x: pad, y: pad, width: w - pad * 2, height: h - pad * 2))
    return ctx.makeImage()
}

let args = CommandLine.arguments
if args.count < 4 { fail("使い方: jarvis_pdf_ocr <PDF> <ページ> <倍率> [--tile T S] [--rect x,y,w,h ...]", 2) }
guard let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else { fail("PDF を開けない", 3) }
guard let pageNo = Int(args[2]), let page = doc.page(at: pageNo), let scale = Double(args[3]), scale > 0, scale <= 20 else { fail("ページか倍率が正しくない", 4) }
let box = page.bounds(for: .mediaBox)
let W = Int(box.width * CGFloat(scale)), H = Int(box.height * CGFloat(scale))
guard let ctx = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { fail("画像を作れない", 5) }
ctx.setFillColor(gray: 1, alpha: 1)
ctx.fill(CGRect(x: 0, y: 0, width: W, height: H))
ctx.interpolationQuality = .high
ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
ctx.translateBy(x: -box.minX, y: -box.minY)
page.draw(with: .mediaBox, to: ctx)
guard let full = ctx.makeImage() else { fail("画像を作れない", 5) }
emit(["page_count": doc.pageCount, "w": box.width, "h": box.height])

var tile: (Int, Int)? = nil
var rects: [CGRect] = []
var i = 4
while i < args.count {
    if args[i] == "--tile", i + 2 < args.count, let t = Int(args[i + 1]), let s = Int(args[i + 2]), t > 0, s > 0 {
        tile = (t, s)
        i += 3
    } else if args[i] == "--rect" {
        i += 1
        while i < args.count, !args[i].hasPrefix("--") {
            let p = args[i].split(separator: ",").compactMap { Double($0) }
            if p.count == 4 { rects.append(CGRect(x: p[0], y: p[1], width: p[2], height: p[3])) }
            i += 1
        }
    } else {
        i += 1
    }
}

// CGImage の切り出しは左上が原点
func put(_ found: [(String, Float, CGRect)], r: Int, ox: Int, oy: Int, cw: Int, ch: Int) {
    for (t, c, b) in found {
        emit([
            "r": r, "t": t, "c": c,
            "x": (Double(ox) + Double(b.minX) * Double(cw)) / Double(W), "y": (Double(oy) + Double(b.minY) * Double(ch)) / Double(H),
            "w": Double(b.width) * Double(cw) / Double(W), "h": Double(b.height) * Double(ch) / Double(H),
        ])
    }
}

if !rects.isEmpty {
    for (n, r) in rects.enumerated() {
        let px = CGRect(x: r.minX * CGFloat(W), y: r.minY * CGFloat(H), width: r.width * CGFloat(W), height: r.height * CGFloat(H)).integral
        guard let crop = full.cropping(to: px), let big = scaled(crop, by: 4, pad: 40) else { continue }
        for (t, c, _) in recognize(big) {
            emit(["r": n, "t": t, "c": c, "x": Double(r.minX), "y": Double(r.minY), "w": Double(r.width), "h": Double(r.height)])
        }
    }
} else if let (t, s) = tile {
    var ty = 0
    while ty < H - t / 4 {
        var tx = 0
        while tx < W - t / 4 {
            let cw = min(t, W - tx), ch = min(t, H - ty)
            if let crop = full.cropping(to: CGRect(x: tx, y: ty, width: cw, height: ch)) {
                put(recognize(crop), r: -1, ox: tx, oy: ty, cw: cw, ch: ch)
            }
            tx += s
        }
        ty += s
    }
} else {
    put(recognize(full), r: -1, ox: 0, oy: 0, cw: W, ch: H)
}
