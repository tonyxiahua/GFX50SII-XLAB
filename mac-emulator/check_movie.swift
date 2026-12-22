// Independent macOS playback test for a local simulator MOV.
// swift check_movie.swift 120 1440 path/to/DSCF0001.MOV
// swift check_movie.swift 60 180 --size 3840x2160 path/to/DSCF0001.MOV
import AVFoundation
import CoreVideo
import Foundation

enum CheckError: Error {
    case invalid(String)
}

func require(_ ok: Bool, _ detail: String) throws {
    if !ok { throw CheckError.invalid(detail) }
}

func read(_ asset: AVAsset, _ track: AVAssetTrack, _ settings: [String: Any]?,
          sample: (CMSampleBuffer) throws -> Void) async throws {
    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: settings)
    @available(macOS, deprecated: 27)
    func legacyRead() throws {
        reader.add(output)
        try require(reader.startReading(), "reader failed to start")
        while let buffer = output.copyNextSampleBuffer() { try sample(buffer) }
    }
    #if compiler(>=6.2)
    if #available(macOS 26, *) {
        let provider = reader.outputProvider(for: output)
        try reader.start()
        while let next = try await provider.next() {
            try next.withUnsafeSampleBuffer { try sample($0) }
        }
    } else {
        try legacyRead()
    }
    #else
    try legacyRead()
    #endif
    if let error = reader.error { throw error }
    try require(reader.status == .completed, "incomplete playback")
}

func checkTimecode(_ asset: AVAsset, _ track: AVAssetTrack,
                   rate: Int32, ticks: Int64, count: Int, firstLabel: Int) async throws {
    let formats = try await track.load(.formatDescriptions)
    guard formats.count == 1, let format = formats.first else {
        throw CheckError.invalid("missing timecode format")
    }
    let base: UInt32 = ticks == 1 ? UInt32(rate) : 30
    let step = CMTime(value: ticks, timescale: rate)
    try require(CMTimeCodeFormatDescriptionGetFrameQuanta(format) == base &&
                CMTimeCodeFormatDescriptionGetFrameDuration(format) == step &&
                CMTimeCodeFormatDescriptionGetTimeCodeFlags(format) == (ticks == 1 ? 2 : 3),
                "wrong timecode format")
    let repeatCount = rate == 60000 && ticks == 1001 ? 2 : 1
    var labels = 0
    try await read(asset, track, nil) { sample in
        let n = CMSampleBufferGetNumSamples(sample)
        if n == 0 { return }  // AVFoundation can emit an empty edit boundary.
        guard let data = CMSampleBufferGetDataBuffer(sample) else {
            throw CheckError.invalid("missing timecode data")
        }
        try require(CMBlockBufferGetDataLength(data) == 4 * n &&
                    sample.presentationTimeStamp == CMTime(value: Int64(labels)*ticks, timescale: rate) &&
                    sample.duration == CMTime(value: Int64(n)*ticks, timescale: rate),
                    "timecode discontinuity at frame \(labels + 1)")
        for i in 0..<n {
            var word: UInt32 = 0
            let status = CMBlockBufferCopyDataBytes(data, atOffset: 4*i, dataLength: 4, destination: &word)
            try require(status == noErr && UInt32(bigEndian: word) == UInt32(firstLabel + labels / repeatCount),
                        "wrong timecode label at frame \(labels + 1)")
            labels += 1
        }
    }
    try require(labels == count, "incomplete timecode track")
}

@available(macOS 13, *)
func checkSeeks(_ asset: AVAsset, rate: Int32, ticks: Int64, count: Int,
                size: (Int, Int)) async throws -> Int {
    let generator = AVAssetImageGenerator(asset: asset)
    generator.requestedTimeToleranceBefore = .zero
    generator.requestedTimeToleranceAfter = .zero
    // Seek backwards and forwards across the old stall, chunk boundaries and chart wrap.
    let minute = Int(rate) * 60 / Int(ticks)
    var frames = [count-1, 0, 16, 17, 18, 19, 20, 58, 59, 60, 61, 119, 120, 239, 240, count/2, count-2]
    frames += [size.0 / 8 - 1, size.0 / 8]
    if rate == 250 { frames += [249, 250] }
    if count > minute { frames += [minute-1, minute, minute+1] }
    var checked = Set<Int>()
    for index in frames where index >= 0 && index < count && checked.insert(index).inserted {
        let target = CMTime(value: Int64(index) * ticks, timescale: rate)
        let (image, actual) = try await generator.image(at: target)
        try require(actual == target && (image.width, image.height) == size,
                    "inexact seek to frame \(index + 1)")
    }
    return checked.count
}

func check(_ path: String, rate: Int32, ticks: Int64, count: Int, size: (Int, Int),
           firstLabel: Int) async throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let playable = try await asset.load(.isPlayable)
    let video = try await asset.loadTracks(withMediaType: .video)
    let audio = try await asset.loadTracks(withMediaType: .audio)
    let timecode = try await asset.loadTracks(withMediaType: .timecode)
    try require(playable && video.count == 1 && audio.count == 1 && timecode.count == 1,
                "expected playable video, audio and timecode")
    let expected = CMTime(value: Int64(count) * ticks, timescale: rate)
    let duration = try await asset.load(.duration)
    let fps = try await video[0].load(.nominalFrameRate)
    try require(abs(Double(fps) - Double(rate) / Double(ticks)) < 0.001, "wrong nominal rate")
    try require(CMTimeCompare(duration, expected) == 0, "wrong movie duration")
    for track in video + audio + timecode {
        let range = try await track.load(.timeRange)
        try require(range.start == .zero && range.duration == expected, "wrong track duration")
    }
    try await checkTimecode(asset, timecode[0], rate: rate, ticks: ticks, count: count, firstLabel: firstLabel)

    var frames = 0
    try await read(asset, video[0], [
        kCVPixelBufferPixelFormatTypeKey as String: Int(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange)
    ]) { sample in
        guard let image = CMSampleBufferGetImageBuffer(sample) else {
            throw CheckError.invalid("no decoded pixels")
        }
        try require((CVPixelBufferGetWidth(image), CVPixelBufferGetHeight(image)) == size,
                    "wrong image dimensions")
        let pts = CMSampleBufferGetPresentationTimeStamp(sample)
        try require(pts == CMTime(value: Int64(frames) * ticks, timescale: rate),
                    "timestamp mismatch at frame \(frames + 1)")
        frames += 1
    }
    try require(frames == count, "decoded \(frames) of \(count) frames")

    var samples: Int64 = 0
    try await read(asset, audio[0], [
        AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMBitDepthKey: 24,
        AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
        AVLinearPCMIsNonInterleaved: false
    ]) { buffer in
        let pts = CMSampleBufferGetPresentationTimeStamp(buffer)
        try require(pts == CMTime(value: samples, timescale: 48000), "audio discontinuity")
        samples += Int64(CMSampleBufferGetNumSamples(buffer))
    }
    try require(expected == CMTime(value: samples, timescale: 48000), "PCM length differs from video")
    var seeks = 0
    if #available(macOS 13, *) {
        seeks = try await checkSeeks(asset, rate: rate, ticks: ticks, count: count, size: size)
    }
    print(path, "AVFoundation OK", frames, "frames + timecodes", fps, "fps", duration.seconds,
          "s", samples, "PCM", seeks, "exact seeks")
}

let rates: [String: (Int32, Int64)] = [
    "29.97": (30000, 1001), "59.94": (60000, 1001), "60": (60, 1), "120": (120, 1),
    "64": (64, 1), "144": (144, 1), "240": (240, 1), "250": (250, 1)
]
let args = CommandLine.arguments
do {
    guard args.count >= 4, let (rate, ticks) = rates[args[1]],
          let count = Int(args[2]), (1...15000).contains(count) else {
        throw CheckError.invalid("usage: check_movie.swift fps frame_count [--size WxH] [--first-label N] file.MOV ...")
    }
    var size = (1920, 1080)
    var paths = args.dropFirst(3)
    if paths.first == "--size" {
        let parts = paths.dropFirst().first?.split(separator: "x", omittingEmptySubsequences: false)
        guard let parts, parts.count == 2, let w = Int(parts[0]), let h = Int(parts[1]),
              (1920...3840).contains(w), (1080...2160).contains(h), paths.count >= 3 else {
            throw CheckError.invalid("expected --size WxH and a MOV file")
        }
        size = (w, h)
        paths = paths.dropFirst(2)
    }
    var firstLabel = 0
    if paths.first == "--first-label" {
        guard paths.count >= 3, let value = Int(paths[paths.startIndex + 1]), (0...15000).contains(value) else {
            throw CheckError.invalid("expected --first-label and an initial timecode counter")
        }
        firstLabel = value
        paths = paths.dropFirst(2)
    }
    for path in paths {
        try await check(path, rate: rate, ticks: ticks, count: count, size: size, firstLabel: firstLabel)
    }
} catch {
    print(error)
    exit(1)
}
