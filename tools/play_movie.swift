// Real-time display-output probe. Decode integrity and recorded bit depth are checked separately.
import Foundation
import AVFoundation
import QuartzCore

private struct Failure: Error {
    let stage: String
    init(_ message: String) { stage = message }
}

private func report(_ value: [String: Any], _ code: Int32) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    FileHandle.standardOutput.write(data + Data([10]))
    exit(code)
}

private func rounded(_ value: Double) -> Double { (value * 100000).rounded() / 100000 }

// Sample a grid across the displayed image. No images, filenames or hashes leave this process.
// A static subject is legal, so we report changes without requiring motion for acceptance.
private func sample(_ buffer: CVPixelBuffer) throws -> UInt64 {
    guard CVPixelBufferGetPixelFormatType(buffer) == kCVPixelFormatType_32BGRA,
          CVPixelBufferLockBaseAddress(buffer, .readOnly) == kCVReturnSuccess else {
        throw Failure("pixel_format")
    }
    defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
    let width = CVPixelBufferGetWidth(buffer)
    let height = CVPixelBufferGetHeight(buffer)
    let strideBytes = CVPixelBufferGetBytesPerRow(buffer)
    guard let data = CVPixelBufferGetBaseAddress(buffer), width > 0, height > 0,
          strideBytes >= 4 * width else { throw Failure("empty_frame") }
    var hash: UInt64 = 14695981039346656037
    for y in stride(from: 0, to: height, by: max(1, height/72)) {
        let row = data.advanced(by: y * strideBytes).assumingMemoryBound(to: UInt32.self)
        for x in stride(from: 0, to: width, by: max(1, width/128)) {
            hash = (hash ^ UInt64(row[x])) &* 1099511628211
        }
    }
    return hash
}

private func frameSample(_ output: AVPlayerItemVideoOutput, _ time: CMTime) throws -> (Double, UInt64)? {
    #if compiler(>=6.4)
    if #available(macOS 27.0, *) {
        let result = output.pixelBufferAndDisplayTime(forItemTime: time)
        guard let buffer = result.pixelBuffer, result.itemTimeForDisplay.isNumeric else { return nil }
        return (result.itemTimeForDisplay.seconds, try buffer.withUnsafeBuffer { try sample($0) })
    } else {
        return try legacySample(output, time)
    }
    #else
    return try legacySample(output, time)
    #endif
}

@available(macOS, deprecated: 27.0)
private func legacySample(_ output: AVPlayerItemVideoOutput, _ time: CMTime) throws -> (Double, UInt64)? {
    var pts = CMTime.invalid
    guard let buffer = output.copyPixelBuffer(forItemTime: time, itemTimeForDisplay: &pts),
          pts.isNumeric else { return nil }
    return (pts.seconds, try sample(buffer))
}

private func videoOutput() -> AVPlayerItemVideoOutput {
    #if compiler(>=6.4)
    if #available(macOS 27.0, *) {
        let format = CVPixelFormatType(rawValue: kCVPixelFormatType_32BGRA)
        return AVPlayerItemVideoOutput(pixelBufferAttributes: CVPixelBufferAttributes(pixelFormatTypes: [format]))
    } else {
        return legacyVideoOutput()
    }
    #else
    return legacyVideoOutput()
    #endif
}

@available(macOS, deprecated: 27.0)
private func legacyVideoOutput() -> AVPlayerItemVideoOutput {
    return AVPlayerItemVideoOutput(pixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
    ])
}

private struct Pass {
    var first: Double?
    var last: Double?
    var fingerprint: UInt64?
    var frames = 0
    var changed = 0
    var gap = 0.0

    mutating func pull(_ output: AVPlayerItemVideoOutput) throws {
        let time = output.itemTime(forHostTime: CACurrentMediaTime())
        guard time.isNumeric, output.hasNewPixelBuffer(forItemTime: time) else { return }
        guard let (position, value) = try frameSample(output, time) else { return }
        if let previous = last {
            guard position >= previous else { throw Failure("backwards_pts") }
            if position == previous { return }
            gap = max(gap, position - previous)
        }
        if let old = fingerprint, old != value { changed += 1 }
        fingerprint = value
        if first == nil { first = position }
        last = position
        frames += 1
    }
}

private final class Events: @unchecked Sendable {
    private let lock = NSLock()
    private var end = false
    private var stalls = 0
    func markEnd() { lock.withLock { end = true } }
    func markStall() { lock.withLock { stalls += 1 } }
    var ended: Bool { lock.withLock { end } }
    var waits: Int { lock.withLock { stalls } }
}

@main
@MainActor
struct Probe {
    static func main() async {
        do {
            guard CommandLine.arguments.count == 2 else { throw Failure("arguments") }
            let url = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
            guard !["/Volumes/", "/dev/", "/media/", "/mnt/"].contains(where: url.path.hasPrefix),
                  ["mov", "mp4"].contains(url.pathExtension.lowercased()),
                  try url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true
            else { throw Failure("local_copy") }
            let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
            guard try await asset.load(.isPlayable),
                  let video = try await asset.loadTracks(withMediaType: .video).first else {
                throw Failure("not_playable")
            }
            let duration = try await video.load(.timeRange).duration.seconds
            let fps = Double(try await video.load(.nominalFrameRate))
            guard duration.isFinite && duration >= 0.4 && fps >= 1 && fps <= 300 else {
                throw Failure("duration_or_rate")
            }
            let output = videoOutput()
            let item = AVPlayerItem(asset: asset)
            item.add(output)
            let player = AVPlayer(playerItem: item)
            player.isMuted = true
            player.allowsExternalPlayback = false
            player.actionAtItemEnd = .pause
            let events = Events()
            let center = NotificationCenter.default
            let end = center.addObserver(forName: AVPlayerItem.didPlayToEndTimeNotification,
                                         object: item, queue: nil) { _ in events.markEnd() }
            let stall = center.addObserver(forName: AVPlayerItem.playbackStalledNotification,
                                           object: item, queue: nil) { _ in events.markStall() }
            defer {
                player.pause()
                center.removeObserver(end)
                center.removeObserver(stall)
            }
            let ready = CACurrentMediaTime()
            while item.status != .readyToPlay {
                guard item.status != .failed && CACurrentMediaTime() < ready + 10 else {
                    throw Failure("prepare")
                }
                try await Task.sleep(nanoseconds: 5_000_000)
            }
            var play = Pass()
            let start = CACurrentMediaTime()
            player.play()
            while !events.ended {
                guard item.status != .failed && CACurrentMediaTime() < start + duration + 10 else {
                    throw Failure("play")
                }
                try play.pull(output)
                try await Task.sleep(nanoseconds: 1_500_000)
            }
            let elapsed = CACurrentMediaTime() - start
            player.pause()
            let midpoint = floor(duration * fps / 2 + 0.0001) / fps
            let sought = await player.seek(to: CMTime(seconds: midpoint, preferredTimescale: 60000),
                                           toleranceBefore: .zero, toleranceAfter: .zero)
            guard sought else { throw Failure("seek") }
            var replay = Pass()
            let restart = CACurrentMediaTime()
            player.play()
            while (replay.last ?? -1) < midpoint + min(0.32, duration * 0.24) {
                guard item.status != .failed && CACurrentMediaTime() < restart + 5 else {
                    throw Failure("resume")
                }
                try replay.pull(output)
                try await Task.sleep(nanoseconds: 1_500_000)
            }
            player.pause()
            let tolerance = max(0.085, 2.1/fps)
            let resumed = abs((replay.first ?? -1) - midpoint) <= tolerance && replay.frames >= 2
            let passed = events.ended && events.waits == 0 && resumed &&
                elapsed >= duration * 0.95 && elapsed < duration * 1.05 + 1 &&
                (play.first ?? duration) <= tolerance && (play.last ?? -1) >= duration - tolerance &&
                play.gap <= max(0.125, 3.1/fps) && play.frames >= 3
            report(["passed": passed, "reached_end": events.ended, "seek_resumed": resumed,
                    "stalls": events.waits, "sampled_frames": play.frames, "changed_samples": play.changed,
                    "first_pts": rounded(play.first ?? -1), "last_pts": rounded(play.last ?? -1),
                    "largest_gap": rounded(play.gap), "seek_pts": rounded(replay.first ?? -1),
                    "resumed_pts": rounded(replay.last ?? -1), "wall_seconds": rounded(elapsed),
                    "duration": rounded(duration)], passed ? 0 : 1)
        } catch {
            report(["passed": false, "stage": (error as? Failure)?.stage ?? "asset"], 1)
        }
    }
}
