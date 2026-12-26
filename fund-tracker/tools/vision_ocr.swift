import AppKit
import Foundation
import Vision

struct OCRItem: Codable {
    let y: Double
    let x: Double
    let w: Double
    let h: Double
    let conf: Float
    let text: String
}

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: vision_ocr <image_path>\n", stderr)
    exit(1)
}

let path = args[1]
guard let image = NSImage(contentsOfFile: path),
      let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    fputs("Failed to load image: \(path)\n", stderr)
    exit(2)
}

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["zh-Hans", "en-US"]
req.usesLanguageCorrection = false

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([req])
} catch {
    fputs("Vision OCR failed: \(error)\n", stderr)
    exit(3)
}

let obs = (req.results ?? []).sorted { a, b in
    let ay = 1.0 - a.boundingBox.midY
    let by = 1.0 - b.boundingBox.midY
    if abs(ay - by) > 0.012 { return ay < by }
    return a.boundingBox.minX < b.boundingBox.minX
}

var out: [OCRItem] = []
for o in obs {
    if let top = o.topCandidates(1).first {
        let b = o.boundingBox
        out.append(OCRItem(y: 1.0 - b.midY, x: b.minX, w: b.width, h: b.height, conf: top.confidence, text: top.string))
    }
}

let enc = JSONEncoder()
enc.outputFormatting = [.prettyPrinted]
if let data = try? enc.encode(out), let str = String(data: data, encoding: .utf8) {
    print(str)
}
