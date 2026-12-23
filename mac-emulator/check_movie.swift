// Independent macOS playback test for a local simulator MOV.
// swift check_movie.swift 120 1440 path/to/DSCF0001.MOV
// swift check_movie.swift 60 180 --size 3840x2160 path/to/DSCF0001.MOV
import AVFoundation
import CoreVideo
import CryptoKit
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
    let dropFrame = ticks == 1001 && (rate == 30000 || rate == 60000)
    let base: UInt32 = dropFrame ? 30 : UInt32((Int64(rate) + ticks/2) / ticks)
    let step = CMTime(value: ticks, timescale: rate)
    try require(CMTimeCodeFormatDescriptionGetFrameQuanta(format) == base &&
                CMTimeCodeFormatDescriptionGetFrameDuration(format) == step &&
                CMTimeCodeFormatDescriptionGetTimeCodeFlags(format) == (dropFrame ? 3 : 2),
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

// Requesting a v210 output alone also accepts an upsampled 4:2:0 movie.
// Require this encoder's source SPS and the chart in the decoded pixels.
func checkSource(_ track: AVAssetTrack, size: (Int, Int), rate: Int32, ticks: Int64) async throws {
    let blocks = Int64(((size.0 + 15) / 16) * ((size.1 + 15) / 16))
    let levels: [(UInt8, Int64, Int64)] = [
        (40, 8192, 245760), (42, 8704, 522240),
        (51, 36864, 983040), (52, 36864, 2073600),
        (60, 139264, 4177920), (61, 139264, 8355840), (62, 139264, 16711680)
    ]
    let first: UInt8 = size == (1920, 1080) ? 40 : 51
    let expected = levels.first {
        $0.0 >= first && blocks <= $0.1 && blocks * Int64(rate) <= $0.2 * ticks
    }?.0
    let descriptions = try await track.load(.formatDescriptions)
    guard descriptions.count == 1, let format = descriptions.first,
          CMFormatDescriptionGetMediaSubType(format) == kCMVideoCodecType_H264 else {
        throw CheckError.invalid("expected one AVC description")
    }
    var data: UnsafePointer<UInt8>?
    var length = 0
    let status = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
        format, parameterSetIndex: 0, parameterSetPointerOut: &data,
        parameterSetSizeOut: &length, parameterSetCountOut: nil, nalUnitHeaderLengthOut: nil)
    // After the NAL, profile, constraint and level bytes, the first four
    // ue(v) fields are SPS ID 0, chroma 2, and two depth offsets of 2.
    // Their codes are 1 011 011 011 (ten bits).
    guard status == noErr, let p = data, length >= 6,
          p[0] & 31 == 7, p[1] == 122, p[2] == 0x10,
          p[4] == 0xb6, p[5] & 0xc0 == 0xc0 else {
        throw CheckError.invalid("missing 10-bit High 4:2:2 Intra SPS")
    }
    guard let atoms = CMFormatDescriptionGetExtension(
              format, extensionKey: kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms
          ) as? [String: Any], let avcc = atoms["avcC"] as? Data, avcc.count >= 8,
          avcc.prefix(6) == Data([1, p[1], p[2], p[3], 255, 225]) else {
        throw CheckError.invalid("AVC configuration and SPS disagree")
    }
    // The separate R23 1080p recording package uses level 4.1 at all three
    // ceilings. Recognize that exact avcC only, leave legacy charts strict.
    let r23 = size == (1920, 1080) && rate == 30000 && ticks == 1001 &&
        SHA256.hash(data: avcc).map { String(format: "%02x", $0) }.joined() ==
        "2b8f07f373fe37d8dbb75c81b5b5ba408fbe7fded318e622b0376593f357adde"
    try require(p[3] == (r23 ? 41 : expected), "unexpected 4:2:2 SPS level")
}

// Normalize v210 groups to the same order as native yuv422p10le crops:
// frame by frame, Y plane, Cb plane, Cr plane, with no pitch padding.
struct ProbeDigests {
    let side: Int
    let fullFrame: Bool
    private var full = SHA256()
    private var tile = SHA256()
    private var grain = SHA256()

    init(side: Int, fullFrame: Bool) {
        self.side = side
        self.fullFrame = fullFrame
    }

    private func planar(_ base: UnsafeMutableRawPointer, pitch: Int, length: Int,
                        x: Int, y: Int, width: Int, height: Int) throws -> Data {
        try require(x >= 0 && y >= 0 && x % 6 == 0 && width % 2 == 0 && pitch % 4 == 0 &&
                    (x + width + 5) / 6 * 16 <= pitch && (y + height) * pitch <= length,
                    "v210 crop outside the active image")
        let count = width * height
        var data = Data(count: 4 * count)
        data.withUnsafeMutableBytes { (dst: UnsafeMutableRawBufferPointer) in
            let values = dst.bindMemory(to: UInt16.self)
            for line in 0..<height {
                let bytes = base.advanced(by: (y + line) * pitch + (x / 6) * 16)
                let words = bytes.assumingMemoryBound(to: UInt32.self)
                for group in 0..<(width / 6) {
                    let row = line * width + group * 6
                    let cb = count + row / 2, cr = cb + count / 2
                    let a = UInt32(littleEndian: words[4 * group])
                    let b = UInt32(littleEndian: words[4 * group + 1])
                    let c = UInt32(littleEndian: words[4 * group + 2])
                    let d = UInt32(littleEndian: words[4 * group + 3])
                    values[row] = UInt16((a >> 10) & 1023).littleEndian
                    values[row + 1] = UInt16(b & 1023).littleEndian
                    values[row + 2] = UInt16((b >> 20) & 1023).littleEndian
                    values[row + 3] = UInt16((c >> 10) & 1023).littleEndian
                    values[row + 4] = UInt16(d & 1023).littleEndian
                    values[row + 5] = UInt16((d >> 20) & 1023).littleEndian
                    values[cb] = UInt16(a & 1023).littleEndian
                    values[cb + 1] = UInt16((b >> 10) & 1023).littleEndian
                    values[cb + 2] = UInt16((c >> 20) & 1023).littleEndian
                    values[cr] = UInt16((a >> 20) & 1023).littleEndian
                    values[cr + 1] = UInt16(c & 1023).littleEndian
                    values[cr + 2] = UInt16((d >> 10) & 1023).littleEndian
                }
                // At 2048 or 2656 pixels, a padded v210 group has only one
                // or two active pixel pairs. Never hash the padding as samples.
                let remaining = width % 6
                if remaining != 0 {
                    let last = 4 * (width / 6)
                    let row = (line + 1) * width - remaining
                    let cb = count + row / 2, cr = cb + count / 2
                    let a = UInt32(littleEndian: words[last])
                    let b = UInt32(littleEndian: words[last + 1])
                    values[row] = UInt16((a >> 10) & 1023).littleEndian
                    values[row + 1] = UInt16(b & 1023).littleEndian
                    values[cb] = UInt16(a & 1023).littleEndian
                    values[cr] = UInt16((a >> 20) & 1023).littleEndian
                    if remaining == 4 {
                        let c = UInt32(littleEndian: words[last + 2])
                        values[row + 2] = UInt16((b >> 20) & 1023).littleEndian
                        values[row + 3] = UInt16((c >> 10) & 1023).littleEndian
                        values[cb + 1] = UInt16((b >> 10) & 1023).littleEndian
                        values[cr + 1] = UInt16(c & 1023).littleEndian
                    }
                }
            }
        }
        return data
    }

    mutating func append(_ image: CVPixelBuffer, _ base: UnsafeMutableRawPointer, _ pitch: Int) throws {
        let length = CVPixelBufferGetDataSize(image)
        if fullFrame {
            let frame = try planar(base, pitch: pitch, length: length, x: 0, y: 0,
                                   width: CVPixelBufferGetWidth(image),
                                   height: CVPixelBufferGetHeight(image))
            full.update(data: frame)
        }
        let marker = try planar(base, pitch: pitch, length: length,
                                x: 96, y: 24, width: 96, height: 4)
        tile.update(data: marker)
        if side != 0 {
            let x = (CVPixelBufferGetWidth(image) - side) / 2
            let y = CVPixelBufferGetHeight(image) / 4
            let moving = try planar(base, pitch: pitch, length: length,
                                    x: x, y: y, width: side, height: side)
            grain.update(data: moving)
        }
    }

    func matchDecodedFrameHash(_ expected: String) throws {
        let hash = full.finalize().map { String(format: "%02x", $0) }.joined()
        try require(hash == expected, "mismatch between v210 and independent planar decode")
    }

    func report() {
        func hex(_ state: SHA256) -> String {
            state.finalize().map { String(format: "%02x", $0) }.joined()
        }
        if fullFrame { print("v210 full SHA-256", hex(full)) }
        print("v210 planar SHA-256", hex(tile), side == 0 ? "-" : hex(grain))
    }
}

func checkChart(_ image: CVPixelBuffer, previous: Bool?, frame: Int,
                probes: inout ProbeDigests) throws -> Bool {
    try require(CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess,
                "unable to lock v210 output")
    defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
    let pitch = CVPixelBufferGetBytesPerRow(image)
    guard let base = CVPixelBufferGetBaseAddress(image), pitch >= 512,
          CVPixelBufferGetDataSize(image) >= pitch * 28 else {
        throw CheckError.invalid("invalid v210 buffer")
    }
    // First word of a six-pixel v210 group is Cb, Y, Cr. Sample near
    // the centre of each of the four bands at x = 108, 132, 156, 180.
    var phase: Bool?
    for y in 24..<28 {
        for band in 0..<4 {
            let offset = pitch * y + (18 + 4 * band) * 16
            let word = UInt32(littleEndian: base.load(fromByteOffset: offset, as: UInt32.self))
            let cb = Int(word & 1023)
            let luma = Int((word >> 10) & 1023)
            let cr = Int((word >> 20) & 1023)
            if phase == nil { phase = cb > cr }
            let high = (phase == true) != (y % 2 == 1)
            try require(abs(cb - (high ? 766 : 257)) <= 4 &&
                        abs(cr - (high ? 254 : 769)) <= 4 && luma == 448 + band,
                        "bad 4:2:2 tile at frame \(frame), row \(y), band \(band), \(cb)/\(luma)/\(cr)")
        }
    }
    guard let phase, phase != previous else {
        throw CheckError.invalid("unchanged chroma at frame \(frame)")
    }
    try probes.append(image, base, pitch)
    return phase
}

func check(_ path: String, rate: Int32, ticks: Int64, count: Int, size: (Int, Int),
           firstLabel: Int, use422: Bool, grainSide: Int, fullFrame: Bool,
           dcDecodeHash: String?) async throws {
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

    if use422 { try await checkSource(video[0], size: size, rate: rate, ticks: ticks) }
    let pixelFormat = use422 ? kCVPixelFormatType_422YpCbCr10 : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
    var frames = 0
    var probes = ProbeDigests(side: grainSide, fullFrame: fullFrame)
    var phase: Bool?
    try await read(asset, video[0], [
        kCVPixelBufferPixelFormatTypeKey as String: Int(pixelFormat)
    ]) { sample in
        guard let image = CMSampleBufferGetImageBuffer(sample) else {
            throw CheckError.invalid("no decoded pixels")
        }
        try require((CVPixelBufferGetWidth(image), CVPixelBufferGetHeight(image)) == size &&
                    CVPixelBufferGetPixelFormatType(image) == pixelFormat, "wrong image layout")
        if dcDecodeHash != nil {
            // The DC preview intentionally averages the chart outside its center.
            // Compare every *decoded* component to a separate decoder instead.
            try require(CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess,
                        "cannot lock decoded preview")
            defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
            guard let base = CVPixelBufferGetBaseAddress(image) else {
                throw CheckError.invalid("missing v210 preview buffer")
            }
            try probes.append(image, base, CVPixelBufferGetBytesPerRow(image))
        } else if use422 {
            phase = try checkChart(image, previous: phase, frame: frames + 1, probes: &probes)
        }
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
    if let expected = dcDecodeHash {
        try probes.matchDecodedFrameHash(expected)
        print("DC preview matched independent decoder, not lossless source")
    }
    if use422 { probes.report() }
    print(path, "AVFoundation OK", frames, "frames + timecodes", fps, "fps", duration.seconds,
          "s", samples, "PCM", seeks, "exact seeks", use422 ? "10-bit 4:2:2 verified" : "legacy playback")
}

let rates: [String: (Int32, Int64)] = [
    "25": (25000, 1000), "24": (24000, 1000), "23.98": (24000, 1001),
    "29.97": (30000, 1001), "59.94": (60000, 1001), "60": (60, 1), "120": (120, 1),
    "64": (64, 1), "144": (144, 1), "240": (240, 1), "250": (250, 1)
]
let args = CommandLine.arguments
do {
    guard args.count >= 4, let (rate, ticks) = rates[args[1]],
          let count = Int(args[2]), (1...15000).contains(count) else {
        throw CheckError.invalid("usage: check_movie.swift fps frame_count [--size WxH] [--first-label N] [--chroma 422|420] [--grain-side 180|264|384] [--full-frame [--dc-decoded-sha256 SHA256]] file.MOV ...")
    }
    var size = (1920, 1080)
    var paths = args.dropFirst(3)
    if paths.first == "--size" {
        let parts = paths.dropFirst().first?.split(separator: "x", omittingEmptySubsequences: false)
        guard let parts, parts.count == 2, let w = Int(parts[0]), let h = Int(parts[1]),
              (1920...4032).contains(w), (1080...3024).contains(h), paths.count >= 3 else {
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
    var use422 = true
    if paths.first == "--chroma" {
        guard paths.count >= 3, let value = paths.dropFirst().first, ["422", "420"].contains(value) else {
            throw CheckError.invalid("expected --chroma 422 or --chroma 420")
        }
        use422 = value == "422"
        paths = paths.dropFirst(2)
    }
    var grainSide = 0
    if paths.first == "--grain-side" {
        let colorSize = size == (3840, 2160) || size == (4032, 2268) || size == (4032, 3024)
        let widths = ["60": 384, "120": 264, "240": 180, "250": 180]
        guard use422, colorSize, paths.count >= 3, let text = paths.dropFirst().first,
              let value = Int(text), widths[args[1]] == value,
              count <= Int(rate) * (rate == 250 ? 6 : 8) else {
            throw CheckError.invalid("invalid 10-bit color grain geometry or clock")
        }
        grainSide = value
        paths = paths.dropFirst(2)
    }
    let fullFrame = paths.first == "--full-frame"
    if fullFrame {
        try require(use422 && paths.count >= 2, "--full-frame needs a 4:2:2 MOV")
        paths = paths.dropFirst()
    }
    var dcDecodeHash: String?
    if paths.first == "--dc-decoded-sha256" {
        let older = (size == (2656, 1494) || size == (1920, 1080)) && rate == 30000
        let uhd = size == (3840, 2160) && ["29.97", "25", "24", "23.98"].contains(args[1])
        guard fullFrame, (older || uhd), paths.count == 3,
              let digest = paths.dropFirst().first, digest.utf8.count == 64,
              digest.allSatisfy({ "0123456789abcdef".contains($0) }) else {
            throw CheckError.invalid("DC preview needs --full-frame, one digest and one supported R23 clip")
        }
        dcDecodeHash = digest
        paths = paths.dropFirst(2)
    }
    for path in paths {
        try await check(path, rate: rate, ticks: ticks, count: count, size: size,
                        firstLabel: firstLabel, use422: use422, grainSide: grainSide,
                        fullFrame: fullFrame, dcDecodeHash: dcDecodeHash)
    }
} catch {
    print(error)
    exit(1)
}
