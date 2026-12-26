import ApplicationServices
import AppKit
import CoreGraphics
import Foundation
import Vision

struct OCRLine: Codable {
    let y: Double
    let x: Double
    let w: Double
    let h: Double
    let conf: Float
    let text: String
}

struct CrawledTx: Codable {
    let list_timestamp: String
    let list_type: String
    let list_amount: String
    let status: String
    let tx_type: String
    let fund_name: String
    let order_time: String
    let confirm_time: String
    let buy_amount: String
    let confirm_amount: String
    let sell_amount: String
    let shares: String
    let nav: String
    let fee: String
    let channel: String
    let order_id: String
    let pairs: [String: String]
    let raw_lines: [String]
}

struct WindowInfo {
    let wid: Int
    let pid: pid_t
    let rect: CGRect
}

func findOppoWindow() -> WindowInfo? {
    let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    guard let list = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else { return nil }
    for w in list {
        let owner = w[kCGWindowOwnerName as String] as? String ?? ""
        let layer = w[kCGWindowLayer as String] as? Int ?? 0
        if layer == 0 && (owner.contains("投屏") || owner.localizedCaseInsensitiveContains("oppo")) {
            let wid = w[kCGWindowNumber as String] as? Int ?? 0
            let pid = w[kCGWindowOwnerPID as String] as? pid_t ?? 0
            if let b = w[kCGWindowBounds as String] as? [String: Any],
               let x = b["X"] as? Double, let y = b["Y"] as? Double,
               let width = b["Width"] as? Double, let height = b["Height"] as? Double {
                return WindowInfo(wid: wid, pid: pid, rect: CGRect(x: x, y: y, width: width, height: height))
            }
        }
    }
    return nil
}

func activateWindow(_ win: WindowInfo) {
    if let app = NSRunningApplication(processIdentifier: win.pid) {
        app.activate(options: [])
    }
    usleep(120_000)
}

func captureAndOCR(_ win: WindowInfo, tmpPath: String) -> [OCRLine] {
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    proc.arguments = ["-x", "-o", "-l", String(win.wid), tmpPath]
    do {
        try proc.run()
        proc.waitUntilExit()
    } catch {
        return []
    }
    guard proc.terminationStatus == 0,
          let image = NSImage(contentsOfFile: tmpPath),
          let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        return []
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = false
    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([req])
    } catch {
        return []
    }
    let obs = (req.results ?? []).sorted { a, b in
        let ay = 1.0 - a.boundingBox.midY
        let by = 1.0 - b.boundingBox.midY
        if abs(ay - by) > 0.012 { return ay < by }
        return a.boundingBox.minX < b.boundingBox.minX
    }
    var out: [OCRLine] = []
    for o in obs {
        if let top = o.topCandidates(1).first {
            let b = o.boundingBox
            out.append(OCRLine(y: 1.0 - b.midY, x: b.minX, w: b.width, h: b.height, conf: top.confidence, text: top.string))
        }
    }
    return out
}

func detectPage(_ lines: [OCRLine]) -> String {
    for l in lines where l.y >= 0.09 && l.y <= 0.16 {
        if l.text.contains("记录详情") || l.text.contains("交易详情") { return "detail" }
        if l.text.contains("交易记录") { return "list" }
    }
    return "unknown"
}

func detectDetailLoaded(_ lines: [OCRLine]) -> Bool {
    guard detectPage(lines) == "detail" else { return false }
    let joined = lines.map { $0.text }.joined(separator: " ")
    if joined.contains("加载中") { return false }
    let anchors = ["订单号", "买入信息", "卖出信息", "确认信息", "确认份额", "确认卖出份额", "确认买入份额", "确认净值", "撤销", "撤单", "买入产品", "卖出产品", "分红", "转换", "申请已受理"]
    return anchors.contains { joined.contains($0) }
}

func click(_ win: WindowInfo, rx: Double, ry: Double) {
    let pt = CGPoint(x: win.rect.origin.x + win.rect.size.width * rx,
                     y: win.rect.origin.y + win.rect.size.height * ry)
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(50_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(55_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
}

func drag(_ win: WindowInfo, fromX: Double, fromY: Double, toX: Double, toY: Double, steps: Int = 20) {
    let start = CGPoint(x: win.rect.origin.x + win.rect.size.width * fromX,
                        y: win.rect.origin.y + win.rect.size.height * fromY)
    let end = CGPoint(x: win.rect.origin.x + win.rect.size.width * toX,
                      y: win.rect.origin.y + win.rect.size.height * toY)
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: start, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(50_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: start, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(55_000)
    for i in 1...steps {
        let t = Double(i) / Double(steps)
        let cur = CGPoint(x: start.x + (end.x - start.x) * t,
                          y: start.y + (end.y - start.y) * t)
        CGEvent(mouseEventSource: nil, mouseType: .leftMouseDragged, mouseCursorPosition: cur, mouseButton: .left)?.post(tap: .cghidEventTap)
        usleep(16_000)
    }
    usleep(120_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: end, mouseButton: .left)?.post(tap: .cghidEventTap)
}

func normalizeTimestamp(_ raw: String) -> String? {
    // Support YYYY-MM-DD HH:MM:SS and YYYY-MM-DD HH:MM (even when OCR omits the space)
    let pFull = #"(\d{4}-\d{2}-\d{2})\s*(\d{2}:\d{2}:\d{2})"#
    if let re = try? NSRegularExpression(pattern: pFull),
       let m = re.firstMatch(in: raw, range: NSRange(raw.startIndex..., in: raw)),
       let r1 = Range(m.range(at: 1), in: raw),
       let r2 = Range(m.range(at: 2), in: raw) {
        return "\(raw[r1]) \(raw[r2])"
    }
    let pShort = #"(\d{4}-\d{2}-\d{2})\s*(\d{2}:\d{2})"#
    if let re = try? NSRegularExpression(pattern: pShort),
       let m = re.firstMatch(in: raw, range: NSRange(raw.startIndex..., in: raw)),
       let r1 = Range(m.range(at: 1), in: raw),
       let r2 = Range(m.range(at: 2), in: raw) {
        return "\(raw[r1]) \(raw[r2])"
    }
    return nil
}

struct ListRow {
    let timestamp: String
    let yTs: Double
    let listType: String
    let listAmount: String
    let listFund: String
}

func hasBottomBuyButton(_ lines: [OCRLine]) -> Bool {
    return lines.contains { $0.y >= 0.86 && $0.y <= 0.93 && $0.x >= 0.35 && $0.x <= 0.65 && ($0.text == "买入" || $0.text == "再买一笔") }
}

func extractListRows(_ lines: [OCRLine]) -> [ListRow] {
    var rows: [ListRow] = []
    for l in lines where l.y >= 0.19 && l.y <= 0.92 {
        if let ts = normalizeTimestamp(l.text) {
            var rowType = ""
            var rowAmt = ""
            var rowFund = ""
            for other in lines {
                if other.y >= l.y - 0.055 && other.y <= l.y + 0.015 {
                    if other.x < 0.18 {
                        for kw in ["买入", "卖出", "定投", "分红", "转换", "转入", "转出", "红利"] {
                            if other.text.contains(kw) {
                                rowType = kw
                                break
                            }
                        }
                    }
                    if other.x >= 0.14 && other.x <= 0.55 && !other.text.contains("202") && other.text.count >= 4 {
                        if rowFund.isEmpty { rowFund = other.text }
                    }
                    if other.x > 0.55 && (other.text.contains("元") || other.text.contains("份")) {
                        rowAmt = other.text
                    }
                }
            }
            rows.append(ListRow(timestamp: ts, yTs: l.y, listType: rowType, listAmount: rowAmt, listFund: rowFund))
        }
    }
    return rows.sorted { $0.yTs < $1.yTs }
}

func cleanFundName(_ s: String) -> String {
    var out = s.trimmingCharacters(in: .whitespacesAndNewlines)
    for prefix in ["买入 ", "卖出 ", "定投 ", "分红 ", "转换 ", "基金|", "基金｜"] {
        if out.hasPrefix(prefix) {
            out = String(out.dropFirst(prefix.count))
        }
    }
    while let last = out.last, [">", "＞", "〉", "›", "»"].contains(String(last)) {
        out.removeLast()
    }
    return out.trimmingCharacters(in: .whitespacesAndNewlines)
}

func extractOrderIdInline(_ lines: [OCRLine]) -> String {
    for l in lines {
        if l.text.contains("订单号") {
            let pattern = #"\d{16,40}"#
            if let re = try? NSRegularExpression(pattern: pattern),
               let m = re.firstMatch(in: l.text, range: NSRange(l.text.startIndex..., in: l.text)),
               let r = Range(m.range, in: l.text) {
                return String(l.text[r])
            }
        }
    }
    return ""
}

func parseDetail(_ lines: [OCRLine], listRow: ListRow) -> CrawledTx {
    var pairs: [String: String] = [:]

    // Check both Layout A (status at y=0.22..0.29) and Layout B (timeline status + top header at y=0.16..0.21)
    var status = ""
    let joined = lines.map { $0.text }.joined(separator: " ")
    for l in lines where l.y >= 0.22 && l.y <= 0.30 {
        if l.text.contains("成功") || l.text.contains("撤") || l.text.contains("失败") || l.text.contains("受理") {
            status = l.text
            break
        }
    }
    if joined.contains("已撤销") || joined.contains("已撤单") {
        status = "交易已撤销"
    } else if status == "申请已受理" || status.isEmpty {
        if joined.contains("确认份额") || joined.contains("确认卖出份额") || joined.contains("确认买入份额") || joined.contains("确认金额") || joined.contains("资金到账") {
            status = "确认成功"
        }
    }

    // Layout B top header: e.g. [0.174, 0.057] "卖出 示例基金ETF联接C" + [0.175, 0.732] "1,000.00份" + [0.194, 0.053] "2026-08-24 13:47:07"
    var topFund = ""
    var topAmt = ""
    var topTime = ""
    var topType = ""
    for l in lines where l.y >= 0.155 && l.y <= 0.215 {
        if l.x < 0.25 {
            if let ts = normalizeTimestamp(l.text) {
                topTime = ts
            } else {
                for kw in ["买入", "卖出", "定投", "分红", "转换", "转入", "转出", "红利"] {
                    if l.text.hasPrefix(kw) {
                        topType = kw
                        topFund = cleanFundName(l.text)
                        break
                    }
                }
            }
        } else if l.x > 0.55 && (l.text.contains("元") || l.text.contains("份")) {
            topAmt = l.text
        }
    }

    // Pair left-aligned labels (x < 0.24, y in [0.28, 0.88]) with right-aligned values on same y
    let labels = lines.filter { $0.x < 0.24 && $0.y >= 0.28 && $0.y <= 0.88 }
    for lbl in labels {
        let vals = lines.filter { $0.x >= 0.25 && abs($0.y - lbl.y) < 0.016 }
            .sorted { $0.x < $1.x }
            .map { $0.text }
            .joined(separator: " ")
        if !vals.isEmpty {
            let rawKey = lbl.text.trimmingCharacters(in: .whitespacesAndNewlines)
            let key: String
            if rawKey.hasPrefix("手续费") { key = "手续费" }
            else { key = rawKey }
            pairs[key] = vals
        }
    }

    // Determine tx_type
    let txType: String
    if !topType.isEmpty {
        txType = topType
    } else if status.contains("买入") || pairs["买入金额"] != nil || pairs["确认买入份额"] != nil || listRow.listType == "买入" {
        txType = "买入"
    } else if status.contains("卖出") || pairs["卖出份额"] != nil || pairs["确认卖出份额"] != nil || listRow.listType == "卖出" {
        txType = "卖出"
    } else if !listRow.listType.isEmpty {
        txType = listRow.listType
    } else {
        txType = status
    }

    let fundRaw = pairs["买入产品"] ?? pairs["卖出产品"] ?? pairs["基金产品"] ?? pairs["产品名称"] ?? (!topFund.isEmpty ? topFund : listRow.listFund)
    let orderTimeRaw = pairs["买入时间"] ?? pairs["卖出时间"] ?? pairs["交易时间"] ?? (!topTime.isEmpty ? topTime : listRow.timestamp)
    let orderTime = normalizeTimestamp(orderTimeRaw) ?? orderTimeRaw

    // Confirm date / time
    var confirmTime = pairs["确认时间"] ?? pairs["到账时间"] ?? ""
    if confirmTime.isEmpty {
        // Check Layout B timeline for "确认" followed by timestamp line
        for i in 0..<lines.count {
            if lines[i].text.contains("金额确认") || lines[i].text.contains("份额确认") || lines[i].text.contains("确认成功") {
                if i + 1 < lines.count, let ts = normalizeTimestamp(lines[i + 1].text) {
                    confirmTime = ts
                    break
                }
            }
        }
    }

    // Buy amount / Sell amount / Confirm amount
    let confirmAmount = pairs["确认金额"] ?? ""
    var buyAmount = pairs["买入金额"] ?? pairs["申请金额"] ?? ""
    if buyAmount.isEmpty && txType == "买入" {
        if topAmt.contains("元") { buyAmount = topAmt }
        else if listRow.listAmount.contains("元") { buyAmount = listRow.listAmount }
    }
    var sellAmount = pairs["到账金额"] ?? ""
    if sellAmount.isEmpty && txType == "卖出" {
        if !confirmAmount.isEmpty { sellAmount = confirmAmount }
        else if listRow.listAmount.contains("元") { sellAmount = listRow.listAmount }
    }

    let shares = pairs["确认份额"] ?? pairs["确认卖出份额"] ?? pairs["确认买入份额"] ?? pairs["卖出份额"] ?? pairs["买入份额"] ?? (topAmt.contains("份") ? topAmt : "")
    let nav = pairs["确认净值"] ?? pairs["成交净值"] ?? ""
    let fee = pairs["手续费"] ?? ""
    let channel = pairs["付款方式"] ?? pairs["支付方式"] ?? pairs["到账渠道"] ?? pairs["到账方式"] ?? ""
    var orderId = pairs["订单号"] ?? ""
    if orderId.isEmpty {
        orderId = extractOrderIdInline(lines)
    }

    return CrawledTx(
        list_timestamp: listRow.timestamp,
        list_type: listRow.listType,
        list_amount: listRow.listAmount,
        status: status,
        tx_type: txType,
        fund_name: cleanFundName(fundRaw),
        order_time: orderTime,
        confirm_time: confirmTime,
        buy_amount: buyAmount,
        confirm_amount: confirmAmount,
        sell_amount: sellAmount,
        shares: shares,
        nav: nav,
        fee: fee,
        channel: channel,
        order_id: orderId,
        pairs: pairs,
        raw_lines: lines.map { $0.text }
    )
}

func waitForPage(_ win: WindowInfo, target: String, tmpPath: String, timeoutSec: Double = 5.5) -> [OCRLine]? {
    let deadline = Date().addingTimeInterval(timeoutSec)
    while Date() < deadline {
        let lines = captureAndOCR(win, tmpPath: tmpPath)
        if target == "detail" {
            if detectDetailLoaded(lines) {
                // Extra 250ms settle so slide-in animation finishes 100% cleanly!
                usleep(250_000)
                return captureAndOCR(win, tmpPath: tmpPath)
            }
        } else if detectPage(lines) == target {
            usleep(150_000)
            return captureAndOCR(win, tmpPath: tmpPath)
        }
        usleep(220_000)
    }
    return nil
}

// Main execution
// Usage: oppo_crawler <out_json_path> [max_items] [stop_order_ids_csv]
guard AXIsProcessTrusted() else {
    fputs("ERROR: No Accessibility access\n", stderr)
    exit(2)
}
guard let win = findOppoWindow() else {
    fputs("ERROR: OPPO mirroring window not found\n", stderr)
    exit(3)
}

let args = CommandLine.arguments
let outPath = args.count > 1 ? args[1] : "/tmp/oppo_crawled.json"
let maxItems = args.count > 2 ? (Int(args[2]) ?? 200) : 200
let stopOrderIds: Set<String> = args.count > 3 && !args[3].isEmpty
    ? Set(args[3].split(separator: ",").map { String($0).trimmingCharacters(in: .whitespaces) })
    : []
let tmpImg = "/tmp/oppo_crawl_frame.png"

activateWindow(win)
var lines = captureAndOCR(win, tmpPath: tmpImg)
var page = detectPage(lines)
print("INITIAL_PAGE=\(page)")

if page == "detail" {
    click(win, rx: 0.065, ry: 0.119)
    if let backLines = waitForPage(win, target: "list", tmpPath: tmpImg, timeoutSec: 4.5) {
        lines = backLines
        page = "list"
    } else {
        fputs("ERROR: Could not navigate back from detail to list\n", stderr)
        exit(4)
    }
}

guard page == "list" else {
    fputs("ERROR: Not on 交易记录 list page (page=\(page))\n", stderr)
    exit(5)
}

// Step 1: Scroll smoothly to VERY TOP
print("SCROLLING_TO_TOP...")
var prevTopSig = ""
var stableTop = 0
for _ in 0..<10 {
    let rows = extractListRows(lines)
    let sig = rows.map { $0.timestamp }.joined(separator: "|")
    if sig == prevTopSig && !sig.isEmpty {
        stableTop += 1
        if stableTop >= 1 { break }
    } else {
        stableTop = 0
    }
    prevTopSig = sig
    drag(win, fromX: 0.50, fromY: 0.28, toX: 0.50, toY: 0.78, steps: 14)
    usleep(500_000)
    lines = captureAndOCR(win, tmpPath: tmpImg)
    if detectPage(lines) != "list" {
        fputs("ERROR: Left list page while scrolling to top\n", stderr)
        exit(6)
    }
}
print("AT_TOP_VISIBLE=\(extractListRows(lines).map { $0.timestamp })")

// Step 2: Crawl top -> bottom
var seenKeys = Set<String>()
var results: [CrawledTx] = []
var prevBottomSig = ""
var sameBottomCount = 0
var hitStopOrder = false

while results.count < maxItems && !hitStopOrder {
    guard let curWin = findOppoWindow() else { break }
    let rows = extractListRows(lines)
    let hasBuyBtn = hasBottomBuyButton(lines)
    let maxYTs = hasBuyBtn ? 0.845 : 0.885
    let clickable = rows.filter { $0.yTs >= 0.235 && $0.yTs <= maxYTs }
    let sig = rows.map { $0.timestamp }.joined(separator: "|")

    var crawledThisScreen = 0
    for r in clickable {
        let key = "\(r.timestamp)|\(r.listAmount)"
        if seenKeys.contains(key) { continue }

        let clickY = min(max(r.yTs - 0.020, 0.215), hasBuyBtn ? 0.825 : 0.865)
        click(curWin, rx: 0.50, ry: clickY)
        usleep(500_000)

        guard let detailLines = waitForPage(curWin, target: "detail", tmpPath: tmpImg, timeoutSec: 5.5) else {
            let check = captureAndOCR(curWin, tmpPath: tmpImg)
            if detectPage(check) == "detail" {
                let tx = parseDetail(check, listRow: r)
                results.append(tx)
                seenKeys.insert(key)
                crawledThisScreen += 1
                print("CRAWLED_FALLBACK #\(results.count): \(tx.order_time) | \(tx.tx_type) | \(tx.status)")
                fflush(stdout)
                click(curWin, rx: 0.065, ry: 0.119)
                usleep(350_000)
                if let backLines = waitForPage(curWin, target: "list", tmpPath: tmpImg, timeoutSec: 4.5) {
                    lines = backLines
                }
                continue
            }
            if detectPage(check) != "list" {
                fputs("ERROR: Unexpected screen after clicking row \(r.timestamp)\n", stderr)
                break
            }
            continue
        }

        let tx = parseDetail(detailLines, listRow: r)
        if !tx.order_id.isEmpty && stopOrderIds.contains(tx.order_id) {
            print("HIT_KNOWN_ORDER_ID=\(tx.order_id) — INCREMENTAL SYNC DONE!")
            hitStopOrder = true
            click(curWin, rx: 0.065, ry: 0.119)
            usleep(350_000)
            break
        }

        results.append(tx)
        seenKeys.insert(key)
        crawledThisScreen += 1
        print("CRAWLED #\(results.count): \(tx.order_time) | \(tx.fund_name) | \(tx.tx_type) | \(tx.status) | buy=\(tx.buy_amount) sell=\(tx.sell_amount) shares=\(tx.shares) nav=\(tx.nav) fee=\(tx.fee) oid=\(tx.order_id)")
        fflush(stdout)

        click(curWin, rx: 0.065, ry: 0.119)
        usleep(350_000)
        guard let backLines = waitForPage(curWin, target: "list", tmpPath: tmpImg, timeoutSec: 4.5) else {
            fputs("ERROR: Failed to return to list after \(r.timestamp)\n", stderr)
            break
        }
        lines = backLines
    }

    if hitStopOrder { break }

    if crawledThisScreen == 0 && sig == prevBottomSig {
        sameBottomCount += 1
        if sameBottomCount >= 2 {
            print("REACHED_BOTTOM_CLEANLY")
            break
        }
    } else {
        sameBottomCount = 0
    }
    prevBottomSig = sig

    drag(curWin, fromX: 0.50, fromY: 0.74, toX: 0.50, toY: 0.34, steps: 20)
    usleep(550_000)
    lines = captureAndOCR(curWin, tmpPath: tmpImg)
    if detectPage(lines) != "list" {
        fputs("ERROR: Left list page after scroll\n", stderr)
        break
    }
}

let enc = JSONEncoder()
enc.outputFormatting = [.prettyPrinted, .sortedKeys]
if let data = try? enc.encode(results) {
    try? data.write(to: URL(fileURLWithPath: outPath))
    print("SAVED_TOTAL=\(results.count) TO=\(outPath)")
}
