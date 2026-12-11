// vision_ocr_words.swift — offline Apple Vision OCR word boxes for the
// Office Art sticker check (office_art_sticker.py).
//
//   stdin : PNG (or JPEG) bytes of the image to OCR
//   stdout: one JSON object:
//             {"width": W, "height": H, "words": [
//               {"text": "Anna", "left": 0.1, "top": 0.6, "width": 0.3,
//                "height": 0.1, "conf": 0.97, "line": 0, "word": 0}, ...],
//              "lines": [{"text": "Anna Angelis", "conf": 0.97}, ...]}
//
// "left"/"top"/"width"/"height" are normalized Vision coordinates with the
// origin at the BOTTOM-left and y growing upwards; "conf" is 0..1.  The Python
// side maps them onto pixel boxes with a top-left origin and sorts them into
// reading order.  Word boxes come from VNRecognizedText.boundingBox(for:) on
// the exact recognized substring, so the words are never re-segmented.
//
// Everything runs on-device with the native Vision framework: no network
// access and no third-party engine, and there is no tesseract fallback.
//
// Run it directly (macOS 13 or newer, no compilation step needed):
//     swift vision_ocr_words.swift < image.png > words.json
// or compile a small standalone binary:
//     swiftc -O vision_ocr_words.swift -o vision_ocr_words
// An absolute path to such a binary can be exported as OFFICE_ART_VISION_OCR
// for office_art_sticker.py, which runs it as a plain local subprocess.

import Foundation
import CoreGraphics
import ImageIO
import Vision

struct WordRecord: Encodable {
    let text: String
    let left: Double
    let top: Double
    let width: Double
    let height: Double
    let corners: [[Double]] // top-left, top-right, bottom-right, bottom-left in text orientation
    let conf: Double
    let line: Int
    let word: Int
}

struct LineRecord: Encodable {
    let text: String
    let conf: Double
}

struct Payload: Encodable {
    let width: Int
    let height: Int
    let words: [WordRecord]
    // Keep the complete recognition result, including punctuation. Word boxes
    // alone can omit characters or words that have no valid bounding box.
    let lines: [LineRecord]
}

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("vision_ocr_words: " + message + "\n").utf8))
    exit(2)
}

guard #available(macOS 13.0, *) else {
    fail("word bounding boxes need macOS 13 or newer.")
}

let input = FileHandle.standardInput.readDataToEndOfFile()
guard !input.isEmpty else { fail("no image bytes on stdin.") }
guard let source = CGImageSourceCreateWithData(input as CFData, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    fail("cannot decode the image on stdin.")
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false  // exact words only, Vision must not rewrite them
request.recognitionLanguages = ["en-US"]

let handler = VNImageRequestHandler(cgImage: image, options: [:])
do {
    try handler.perform([request])
} catch {
    fail("Vision OCR failed: \(error.localizedDescription)")
}

var words: [WordRecord] = []
var lines: [LineRecord] = []
for (lineIndex, observation) in (request.results ?? []).enumerated() {
    guard let candidate = observation.topCandidates(1).first else {
        lines.append(LineRecord(text: "", conf: 0))
        continue
    }
    let text = candidate.string
    lines.append(LineRecord(text: text, conf: Double(candidate.confidence)))
    var wordIndex = 0
    text.enumerateSubstrings(in: text.startIndex..<text.endIndex, options: [.byWords]) {
        substring, range, _, _ in
        defer { wordIndex += 1 }
        guard let word = substring, !word.isEmpty else { return }
        guard let region = try? candidate.boundingBox(for: range) else { return }
        let box = region.boundingBox
        words.append(WordRecord(text: word,
                                left: Double(box.origin.x),
                                top: Double(box.origin.y),
                                width: Double(box.width),
                                height: Double(box.height),
                                corners: [region.topLeft, region.topRight, region.bottomRight, region.bottomLeft]
                                    .map { [Double($0.x), Double($0.y)] },
                                conf: Double(candidate.confidence),
                                line: lineIndex,
                                word: wordIndex))
    }
}

let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys]
if let data = try? encoder.encode(Payload(width: image.width, height: image.height,
                                         words: words, lines: lines)) {
    FileHandle.standardOutput.write(data)
} else {
    fail("cannot encode the OCR word boxes.")
}
