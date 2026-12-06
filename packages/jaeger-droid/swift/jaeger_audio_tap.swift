// JaegerAI macOS Core Audio Process Tap CLI (public Apple Core Audio Taps API, macOS 14.2+).
// Captures Mac media playback audio separately from the room microphone and outputs
// 16 kHz mono signed 16-bit PCM (or WAV) so Jaeger can watch shows/YouTube without
// mixing media dialogue with the user's room voice or re-capturing its own TTS.

import AudioToolbox
import AVFoundation
import CoreAudio
import Foundation

// MARK: - Core Audio Property Helpers

private func readPropertyData<T>(
    objectID: AudioObjectID,
    selector: AudioObjectPropertySelector,
    scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal,
    element: AudioObjectPropertyElement = kAudioObjectPropertyElementMain,
    defaultValue: T
) throws -> T {
    var address = AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: scope,
        mElement: element
    )
    var value = defaultValue
    var size = UInt32(MemoryLayout<T>.size)
    let err = withUnsafeMutableBytes(of: &value) { rawBuf in
        AudioObjectGetPropertyData(objectID, &address, 0, nil, &size, rawBuf.baseAddress!)
    }
    guard err == noErr else {
        throw NSError(domain: NSOSStatusErrorDomain, code: Int(err), userInfo: [
            NSLocalizedDescriptionKey: "CoreAudio read failed (selector=\(selector), status=\(err))"
        ])
    }
    return value
}

private func readCFStringProperty(
    objectID: AudioObjectID,
    selector: AudioObjectPropertySelector
) -> String? {
    var address = AudioObjectPropertyAddress(
        mSelector: selector,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var cfStr: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let err = AudioObjectGetPropertyData(objectID, &address, 0, nil, &size, &cfStr)
    guard err == noErr, let str = cfStr?.takeRetainedValue() as String? else {
        return nil
    }
    return str.isEmpty ? nil : str
}

private func listProcessObjectIDs() -> [AudioObjectID] {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyProcessObjectList,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size) == noErr,
          size > 0 else {
        return []
    }
    let count = Int(size) / MemoryLayout<AudioObjectID>.size
    var ids = [AudioObjectID](repeating: AudioObjectID(kAudioObjectUnknown), count: count)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &ids) == noErr else {
        return []
    }
    return ids
}

private func translatePID(_ pid: pid_t) -> AudioObjectID? {
    var address = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    var qual = pid
    var objID = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    let err = AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject),
        &address,
        UInt32(MemoryLayout<pid_t>.size),
        &qual,
        &size,
        &objID
    )
    return (err == noErr && objID != AudioObjectID(kAudioObjectUnknown)) ? objID : nil
}

private func listAudioProcessesJSON() -> String {
    var rows: [[String: Any]] = []
    for objID in listProcessObjectIDs() {
        let pid: pid_t = (try? readPropertyData(objectID: objID, selector: kAudioProcessPropertyPID, defaultValue: pid_t(0))) ?? 0
        let runningOut: UInt32 = (try? readPropertyData(objectID: objID, selector: kAudioProcessPropertyIsRunningOutput, defaultValue: UInt32(0))) ?? 0
        let runningIn: UInt32 = (try? readPropertyData(objectID: objID, selector: kAudioProcessPropertyIsRunningInput, defaultValue: UInt32(0))) ?? 0
        let bundle = readCFStringProperty(objectID: objID, selector: kAudioProcessPropertyBundleID) ?? ""
        rows.append([
            "object_id": Int(objID),
            "pid": Int(pid),
            "bundle_id": bundle,
            "running_output": runningOut != 0,
            "running_input": runningIn != 0,
        ])
    }
    let payload: [String: Any] = ["ok": true, "processes": rows]
    let data = (try? JSONSerialization.data(withJSONObject: payload, options: [])) ?? Data("{\"ok\":false}".utf8)
    return String(data: data, encoding: .utf8) ?? "{\"ok\":false}"
}

// MARK: - Linear Resampler to 16 kHz Mono Int16

private final class Mono16kWriter {
    private let targetRate: Double = 16000.0
    private let outHandle: FileHandle
    private var totalPCMBytes: UInt32 = 0
    private let writeWavHeader: Bool

    init(path: String?, wav: Bool) throws {
        self.writeWavHeader = wav
        if let p = path, !p.isEmpty, p != "-" {
            FileManager.default.createFile(atPath: p, contents: nil)
            self.outHandle = try FileHandle(forWritingTo: URL(fileURLWithPath: p))
        } else {
            self.outHandle = FileHandle.standardOutput
        }
        if wav {
            // Reserve 44-byte WAV header (updated on close)
            self.outHandle.write(Data(count: 44))
        }
    }

    func appendFloatInterleaved(_ ptr: UnsafePointer<Float>, frames: Int, channels: Int, sampleRate: Double) {
        guard frames > 0, channels > 0, sampleRate > 0 else { return }
        // Downmix to mono float
        var mono = [Float](repeating: 0, count: frames)
        let invCh = 1.0 / Float(channels)
        for i in 0..<frames {
            var sum: Float = 0
            let base = i * channels
            for c in 0..<channels {
                sum += ptr[base + c]
            }
            mono[i] = sum * invCh
        }
        // Linear resample to 16 kHz
        let outFrames = max(1, Int((Double(frames) * targetRate / sampleRate).rounded()))
        var pcm = [Int16](repeating: 0, count: outFrames)
        let step = Double(max(1, frames - 1)) / Double(max(1, outFrames - 1))
        for i in 0..<outFrames {
            let pos = Double(i) * step
            let idx = min(frames - 1, Int(pos))
            let nxt = min(frames - 1, idx + 1)
            let frac = Float(pos - Double(idx))
            let sample = mono[idx] + (mono[nxt] - mono[idx]) * frac
            let clamped = max(-1.0, min(1.0, sample))
            pcm[i] = Int16(clamped * 32767.0)
        }
        pcm.withUnsafeBytes { raw in
            let data = Data(raw)
            outHandle.write(data)
            totalPCMBytes &+= UInt32(data.count)
        }
    }

    func finish() {
        if writeWavHeader {
            var hdr = Data()
            func u32(_ v: UInt32) { var x = v.littleEndian; hdr.append(Data(bytes: &x, count: 4)) }
            func u16(_ v: UInt16) { var x = v.littleEndian; hdr.append(Data(bytes: &x, count: 2)) }
            hdr.append("RIFF".data(using: .ascii)!)
            u32(36 &+ totalPCMBytes)
            hdr.append("WAVE".data(using: .ascii)!)
            hdr.append("fmt ".data(using: .ascii)!)
            u32(16)
            u16(1)       // PCM
            u16(1)       // Mono
            u32(16000)   // Sample rate
            u32(32000)   // Byte rate
            u16(2)       // Block align
            u16(16)      // Bits per sample
            hdr.append("data".data(using: .ascii)!)
            u32(totalPCMBytes)
            try? outHandle.seek(toOffset: 0)
            outHandle.write(hdr)
        }
        if outHandle !== FileHandle.standardOutput {
            try? outHandle.close()
        }
    }
}

// MARK: - Main Capture Runner

@available(macOS 14.2, *)
private func runCapture(
    targetPIDs: [pid_t],
    excludePIDs: [pid_t],
    seconds: Double,
    outPath: String?,
    wav: Bool
) throws {
    let tapDesc: CATapDescription
    if !targetPIDs.isEmpty {
        let objs = targetPIDs.compactMap { translatePID($0) }
        guard !objs.isEmpty else {
            throw NSError(domain: "JaegerAudioTap", code: 2, userInfo: [
                NSLocalizedDescriptionKey: "None of the target PIDs are active Core Audio processes."
            ])
        }
        tapDesc = CATapDescription(stereoMixdownOfProcesses: objs)
    } else {
        let excludedObjs = excludePIDs.compactMap { translatePID($0) }
        tapDesc = CATapDescription(stereoGlobalTapButExcludeProcesses: excludedObjs)
    }
    tapDesc.uuid = UUID()
    tapDesc.muteBehavior = .unmuted

    var tapID = AudioObjectID(kAudioObjectUnknown)
    var err = AudioHardwareCreateProcessTap(tapDesc, &tapID)
    guard err == noErr, tapID != AudioObjectID(kAudioObjectUnknown) else {
        throw NSError(domain: NSOSStatusErrorDomain, code: Int(err), userInfo: [
            NSLocalizedDescriptionKey: "AudioHardwareCreateProcessTap failed (status=\(err)). Check macOS System Audio Recording permission."
        ])
    }
    defer { _ = AudioHardwareDestroyProcessTap(tapID) }

    let outDevID: AudioDeviceID = try readPropertyData(
        objectID: AudioObjectID(kAudioObjectSystemObject),
        selector: kAudioHardwarePropertyDefaultSystemOutputDevice,
        defaultValue: AudioDeviceID(kAudioObjectUnknown)
    )
    guard let outUID = readCFStringProperty(objectID: outDevID, selector: kAudioDevicePropertyDeviceUID) else {
        throw NSError(domain: "JaegerAudioTap", code: 3, userInfo: [
            NSLocalizedDescriptionKey: "Could not read default system output device UID."
        ])
    }

    let asbd: AudioStreamBasicDescription = try readPropertyData(
        objectID: tapID,
        selector: kAudioTapPropertyFormat,
        defaultValue: AudioStreamBasicDescription()
    )
    let sampleRate = asbd.mSampleRate > 0 ? asbd.mSampleRate : 48000.0

    let aggDesc: [String: Any] = [
        kAudioAggregateDeviceNameKey: "JaegerMediaTap-\(ProcessInfo.processInfo.processIdentifier)",
        kAudioAggregateDeviceUIDKey: UUID().uuidString,
        kAudioAggregateDeviceMainSubDeviceKey: outUID,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
        kAudioAggregateDeviceTapListKey: [[
            kAudioSubTapDriftCompensationKey: true,
            kAudioSubTapUIDKey: tapDesc.uuid.uuidString,
        ]],
    ]

    var aggID = AudioObjectID(kAudioObjectUnknown)
    err = AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &aggID)
    guard err == noErr, aggID != AudioObjectID(kAudioObjectUnknown) else {
        throw NSError(domain: NSOSStatusErrorDomain, code: Int(err), userInfo: [
            NSLocalizedDescriptionKey: "AudioHardwareCreateAggregateDevice failed (status=\(err))."
        ])
    }
    defer { _ = AudioHardwareDestroyAggregateDevice(aggID) }

    let writer = try Mono16kWriter(path: outPath, wav: wav)
    defer { writer.finish() }

    let queue = DispatchQueue(label: "ai.jaeger.audio_tap.io", qos: .userInitiated)
    var ioProcID: AudioDeviceIOProcID?
    err = AudioDeviceCreateIOProcIDWithBlock(&ioProcID, aggID, queue) { _, inInputData, _, _, _ in
        let bufList = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inInputData))
        guard let first = bufList.first, let raw = first.mData else { return }
        let ch = max(1, Int(first.mNumberChannels))
        let totalFloats = Int(first.mDataByteSize) / MemoryLayout<Float>.size
        let frames = totalFloats / ch
        let ptr = raw.assumingMemoryBound(to: Float.self)
        writer.appendFloatInterleaved(ptr, frames: frames, channels: ch, sampleRate: sampleRate)
    }
    guard err == noErr, let procID = ioProcID else {
        throw NSError(domain: NSOSStatusErrorDomain, code: Int(err), userInfo: [
            NSLocalizedDescriptionKey: "AudioDeviceCreateIOProcIDWithBlock failed (status=\(err))."
        ])
    }
    defer {
        _ = AudioDeviceStop(aggID, procID)
        _ = AudioDeviceDestroyIOProcID(aggID, procID)
    }

    err = AudioDeviceStart(aggID, procID)
    guard err == noErr else {
        throw NSError(domain: NSOSStatusErrorDomain, code: Int(err), userInfo: [
            NSLocalizedDescriptionKey: "AudioDeviceStart failed (status=\(err))."
        ])
    }

    let stopSem = DispatchSemaphore(value: 0)
    signal(SIGINT, SIG_IGN)
    signal(SIGTERM, SIG_IGN)
    let sigInt = DispatchSource.makeSignalSource(signal: SIGINT, queue: .global())
    let sigTerm = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
    sigInt.setEventHandler { stopSem.signal() }
    sigTerm.setEventHandler { stopSem.signal() }
    sigInt.resume()
    sigTerm.resume()

    if seconds > 0 {
        _ = stopSem.wait(timeout: .now() + seconds)
    } else {
        stopSem.wait()
    }
}

// MARK: - CLI Argument Parsing

let args = Array(CommandLine.arguments.dropFirst())
if args.contains("--list") {
    print(listAudioProcessesJSON())
    exit(0)
}

var targetPIDs: [pid_t] = []
var excludePIDs: [pid_t] = [ProcessInfo.processInfo.processIdentifier]
var seconds: Double = 0
var outPath: String? = nil
var wav = false

var i = 0
while i < args.count {
    switch args[i] {
    case "--pid":
        if i + 1 < args.count {
            for part in args[i + 1].split(separator: ",") {
                if let p = Int32(part) { targetPIDs.append(p) }
            }
            i += 1
        }
    case "--exclude-pid":
        if i + 1 < args.count {
            for part in args[i + 1].split(separator: ",") {
                if let p = Int32(part) { excludePIDs.append(p) }
            }
            i += 1
        }
    case "--seconds":
        if i + 1 < args.count, let s = Double(args[i + 1]) {
            seconds = s
            i += 1
        }
    case "--out":
        if i + 1 < args.count {
            outPath = args[i + 1]
            i += 1
        }
    case "--wav":
        wav = true
    default:
        break
    }
    i += 1
}

if #available(macOS 14.2, *) {
    do {
        try runCapture(
            targetPIDs: targetPIDs,
            excludePIDs: excludePIDs,
            seconds: seconds,
            outPath: outPath,
            wav: wav
        )
    } catch {
        let msg = "{\"ok\":false,\"error\":\"\(error.localizedDescription.replacingOccurrences(of: "\"", with: "'"))\"}\n"
        FileHandle.standardError.write(Data(msg.utf8))
        exit(1)
    }
} else {
    FileHandle.standardError.write(Data("{\"ok\":false,\"error\":\"Core Audio Process Taps require macOS 14.2+\"}\n".utf8))
    exit(2)
}
