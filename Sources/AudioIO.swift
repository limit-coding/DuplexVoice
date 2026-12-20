import Foundation
import AVFAudio

/// Main-thread API. A playback-only graph never requests the engine's input node.
final class AudioIO {
    var onPCM: ((Data) -> Void)?
    private(set) var echoCancellation = false
    var onFailure: ((String) -> Void)?

    private var engine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var captureTimer: DispatchSourceTimer?
    private var observer: NSObjectProtocol?
    private var generation: UInt64 = 0
    private var pending = 0
    private var paused = false
    private let playbackFormat = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!

    deinit { stop() }

    func start() throws {
        if captureTimer != nil, engine?.isRunning == true { return }
        stop()
        do {
            try open(microphone: true, voiceProcessing: true)
        } catch {
            // Discard the entire graph after a failed VPIO initialization.
            // Reusing it can keep the unavailable aggregate device attached.
            stop()
            try open(microphone: true, voiceProcessing: false)
        }
    }

    private func open(microphone: Bool, voiceProcessing: Bool = false) throws {
        let graph = AVAudioEngine()
        var capture: MicrophoneBuffer?
        if microphone {
            let input = graph.inputNode
            if voiceProcessing {
                try input.setVoiceProcessingEnabled(true)
                guard input.isVoiceProcessingEnabled else { throw audioError("无法启用系统回声消除") }
                input.isVoiceProcessingBypassed = false
            }
            let native = input.outputFormat(forBus: 0)
            guard native.sampleRate > 0, native.channelCount > 0 else {
                throw audioError("没有可用的麦克风，请检查系统声音输入")
            }
            let format: AVAudioFormat
            if voiceProcessing {
                // Both client buses of Apple's aggregate VoiceProcessingIO
                // must agree. Let the mixer resample the 24 kHz TTS input.
                guard let shared = AVAudioFormat(standardFormatWithSampleRate:native.sampleRate,channels:1)
                else { throw audioError("无法配置语音处理格式") }
                format = shared
                graph.connect(graph.mainMixerNode, to:graph.outputNode, format:shared)
            } else {
                format = native
            }
            let pipe = try MicrophoneBuffer(format)
            let sink = AVAudioSinkNode { _, count, data in
                pipe.write(data, count: Int(count))
                return noErr
            }
            graph.attach(sink)
            graph.connect(input, to: sink, format: format)
            capture = pipe
        }
        let output = graph.outputNode.outputFormat(forBus: 0)
        guard output.sampleRate > 0, output.channelCount > 0 else {
            throw audioError("没有可用的音频输出设备")
        }
        let node = AVAudioPlayerNode()
        graph.attach(node)
        graph.connect(node, to: graph.mainMixerNode, format: playbackFormat)
        do { try graph.start() }
        catch { graph.stop(); throw error }
        echoCancellation = voiceProcessing
        engine = graph
        player = node

        // Core Audio posts this on an internal queue. Never tear down the graph there.
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: graph, queue: nil
        ) { [weak self, weak graph] _ in
            DispatchQueue.main.async { [weak self, weak graph] in
                guard let self, let graph, self.engine === graph, !graph.isRunning else { return }
                self.recoverDevice()
            }
        }
        if let capture {
            let timer = DispatchSource.makeTimerSource(queue: .main)
            timer.schedule(deadline: .now(), repeating: .milliseconds(10), leeway: .milliseconds(1))
            timer.setEventHandler { [weak self, weak graph] in
                guard let self, let graph, self.engine === graph else { return }
                do {
                    try capture.drain { packet in
                        if self.engine === graph { self.onPCM?(packet) }
                    }
                } catch {
                    self.stop()
                    self.onFailure?(error.localizedDescription)
                }
            }
            captureTimer = timer
            timer.resume()
        }
    }

    @discardableResult
    private func recoverDevice() -> Bool {
        let listening = captureTimer != nil
        let interrupted = pending > 0
        stop()
        do {
            if listening { try start() }
            if interrupted { onFailure?("音频设备已切换，当前播放已中断") }
            return !interrupted
        } catch {
            onFailure?("无法重新连接音频设备，\(error.localizedDescription)")
            return false
        }
    }

    func stop() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        captureTimer?.cancel()
        captureTimer = nil
        clear()
        engine?.stop()
        player = nil
        engine = nil
        echoCancellation = false
    }

    func play(_ pcm: Data, rate: Int, done: @escaping () -> Void) {
        guard !pcm.isEmpty else { done(); return }
        do {
            let buffer = try playbackBuffer(pcm, rate: rate)
            if let engine, !engine.isRunning, !recoverDevice() { return }
            if engine == nil { try open(microphone: false) }
            guard let player, engine?.isRunning == true else { throw audioError("播放器不可用") }
            let ticket = generation
            pending += 1
            player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
                DispatchQueue.main.async { [weak self] in
                    guard let self, ticket == self.generation, self.engine?.isRunning == true else { return }
                    self.pending -= 1
                    done()
                }
            }
            if !paused && !player.isPlaying { player.play() }
        } catch {
            onFailure?(error.localizedDescription)
        }
    }

    func pause() {
        paused = true
        player?.pause()
    }

    func resume() {
        paused = false
        if pending > 0, engine?.isRunning == true, let player, !player.isPlaying { player.play() }
    }

    func clear() {
        // stop() also releases scheduled buffers and may run their completion handlers.
        generation &+= 1
        pending = 0
        paused = false
        player?.stop()
    }

    private func playbackBuffer(_ data: Data, rate: Int) throws -> AVAudioPCMBuffer {
        guard rate > 0, data.count.isMultiple(of: 2),
              let frames = AVAudioFrameCount(exactly: data.count / 2),
              let format = AVAudioFormat(standardFormatWithSampleRate: Double(rate), channels: 1),
              let source = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames),
              let samples = source.floatChannelData?[0] else { throw audioError("无效的 PCM 音频") }
        source.frameLength = frames
        data.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            for i in 0..<Int(frames) {
                let sample = bytes.loadUnaligned(fromByteOffset: i * 2, as: Int16.self)
                samples[i] = Float(Int16(littleEndian: sample)) / 32768
            }
        }
        if format.sampleRate == playbackFormat.sampleRate { return source }
        let count = ceil(Double(frames) * playbackFormat.sampleRate / format.sampleRate)
        guard let capacity = AVAudioFrameCount(exactly: count),
              let converted = AVAudioPCMBuffer(pcmFormat: playbackFormat, frameCapacity: capacity),
              let converter = AVAudioConverter(from: format, to: playbackFormat) else {
            throw audioError("不支持该播放采样率")
        }
        try convert(converter, source, converted, final: true)
        guard converted.frameLength > 0 else { throw audioError("播放重采样失败") }
        return converted
    }
}

/// The sink runs on the I/O thread. Only copy the processed channel into preallocated
/// storage there. Avoid mixing extra device/reference channels back into the uplink.
private final class MicrophoneBuffer {
    private let lock = NSLock()
    private var filling: AVAudioPCMBuffer
    private var draining: AVAudioPCMBuffer
    private let output: AVAudioPCMBuffer
    private let converter: AVAudioConverter
    private var partial = Data()

    init(_ format: AVAudioFormat) throws {
        guard format.sampleRate > 0, format.channelCount > 0, format.commonFormat == .pcmFormatFloat32,
              let mono = AVAudioFormat(standardFormatWithSampleRate: format.sampleRate, channels: 1),
              let destination = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000,
                                              channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: mono, to: destination),
              let capacity = AVAudioFrameCount(exactly: ceil(format.sampleRate)),
              let a = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: capacity),
              let b = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: capacity),
              let out = AVAudioPCMBuffer(pcmFormat: destination, frameCapacity: 16_512) else {
            throw audioError("麦克风格式不可用，请检查输入设备")
        }
        filling = a
        draining = b
        output = out
        self.converter = converter
    }

    func write(_ list: UnsafePointer<AudioBufferList>, count: Int) {
        guard list.pointee.mNumberBuffers > 0, count > 0 else { return }
        let first = list.pointee.mBuffers
        let stride = Int(first.mNumberChannels)
        guard let data = first.mData, stride > 0, Int(first.mDataByteSize) >= count * stride * 4,
              lock.try() else { return }
        defer { lock.unlock() }
        let offset = filling.frameLength
        guard count <= Int(filling.frameCapacity - offset), let channel = filling.floatChannelData?[0] else { return }
        let src = data.assumingMemoryBound(to: Float.self)
        let dst = channel.advanced(by: Int(offset))
        if stride == 1 {
            dst.update(from: src, count: count)
        } else {
            for i in 0..<count { dst[i] = src[i * stride] }
        }
        filling.frameLength = offset + AVAudioFrameCount(count)
    }

    func drain(_ send: (Data) -> Void) throws {
        draining.frameLength = 0
        lock.lock()
        swap(&draining, &filling)
        lock.unlock()
        guard draining.frameLength > 0 else { return }
        try convert(converter, draining, output, final: false)
        guard let bytes = output.audioBufferList.pointee.mBuffers.mData else { return }
        partial.append(bytes.assumingMemoryBound(to: UInt8.self), count: Int(output.frameLength) * 2)
        while partial.count >= 1024 {
            let packet = partial.prefix(1024)
            partial.removeFirst(1024)
            send(Data(packet))
        }
    }
}

// A live converter retains resampling state across callbacks. Only finite playback
// buffers end the stream, allowing the converter to flush its filter tail.
private func convert(_ converter: AVAudioConverter, _ source: AVAudioPCMBuffer,
                     _ destination: AVAudioPCMBuffer, final: Bool) throws {
    destination.frameLength = 0
    var supplied = false
    var error: NSError?
    let status = converter.convert(to: destination, error: &error) { _, state in
        if supplied {
            state.pointee = final ? .endOfStream : .noDataNow
            return nil
        }
        supplied = true
        state.pointee = .haveData
        return source
    }
    if let error { throw error }
    if status == .error { throw audioError("音频格式转换失败") }
}

private func audioError(_ message: String) -> NSError {
    NSError(domain: "DuplexVoice.Audio", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
}
