import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

/// Optional on-device Apple Intelligence (`FoundationModels`, iOS 26+) adapter.
/// Supports both single-shot and streaming responses for zero-latency offline
/// triage, summarization, and scratchpad tasks while keeping the Mac Gateway
/// as the primary agent brain.
enum JaegerAppleIntelligence {
    static var isAvailable: Bool {
        #if canImport(FoundationModels)
        if #available(iOS 26.0, *) {
            return SystemLanguageModel.default.isAvailable
        }
        #endif
        return false
    }

    static func respond(to prompt: String) async -> (ok: Bool, text: String?, error: String?) {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return (false, nil, "Prompt is empty.")
        }
        #if canImport(FoundationModels)
        if #available(iOS 26.0, *) {
            guard SystemLanguageModel.default.isAvailable else {
                return (false, nil, "Apple Intelligence on-device model is unavailable on this device.")
            }
            do {
                let session = LanguageModelSession()
                let response = try await session.respond(to: trimmed)
                return (true, response.content, nil)
            } catch {
                return (false, nil, error.localizedDescription)
            }
        }
        #endif
        return (false, nil, "Apple Intelligence requires iOS 26+ with FoundationModels.")
    }

    static func stream(
        prompt: String,
        onChunk: @escaping @Sendable (_ chunk: String, _ done: Bool, _ error: String?) async -> Void
    ) async {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            await onChunk("", true, "Prompt is empty.")
            return
        }
        #if canImport(FoundationModels)
        if #available(iOS 26.0, *) {
            guard SystemLanguageModel.default.isAvailable else {
                await onChunk("", true, "Apple Intelligence on-device model is unavailable on this device.")
                return
            }
            do {
                let session = LanguageModelSession()
                let stream = session.streamResponse(to: trimmed)
                var previous = ""
                for try await partial in stream {
                    let full = partial.content
                    let delta = full.hasPrefix(previous) ? String(full.dropFirst(previous.count)) : full
                    previous = full
                    if !delta.isEmpty {
                        await onChunk(delta, false, nil)
                    }
                }
                await onChunk("", true, nil)
                return
            } catch {
                await onChunk("", true, error.localizedDescription)
                return
            }
        }
        #endif
        await onChunk("", true, "Apple Intelligence requires iOS 26+ with FoundationModels.")
    }
}
