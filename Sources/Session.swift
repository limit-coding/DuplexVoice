import SwiftUI
import AVFoundation

struct Message: Identifiable {
    let id = UUID()
    let turn: Int
    let user: Bool
    var text: String
    var cut = false
}

struct Speaker: Identifiable {
    let id: String
    let label: String
    static let all = [
        Speaker(id:"vivian",label:"Vivian · 明亮女声"),
        Speaker(id:"serena",label:"Serena · 温柔女声"),
        Speaker(id:"uncle_fu",label:"傅叔 · 醇厚男声"),
        Speaker(id:"dylan",label:"Dylan · 北京男声"),
        Speaker(id:"eric",label:"Eric · 四川男声"),
        Speaker(id:"ryan",label:"Ryan · 活力男声"),
        Speaker(id:"aiden",label:"Aiden · 阳光男声"),
        Speaker(id:"ono_anna",label:"Ono Anna · 俏皮女声"),
        Speaker(id:"sohee",label:"Sohee · 柔和女声")
    ]
}

final class Session: ObservableObject {
    @Published var speaker: String = Speaker.all.first { $0.id == UserDefaults.standard.string(forKey:"speaker") }?.id ?? "vivian"
    func selectSpeaker(_ id:String) {
        guard Speaker.all.contains(where: { $0.id == id }) else { return }
        speaker = id
        UserDefaults.standard.set(id,forKey:"speaker")
        if ready { send(["event":"speaker","speaker":id]) }
    }
    @Published var ready = false
    @Published var listening = false
    @Published var echoCancellation = false
    @Published var cloud = false
    @Published var configuring = false
    @Published var state = "正在启动"
    @Published var messages = [Message]()
    @Published var error = ""
    @Published var caption = ""
    @Published var volume = 0.0
    @Published var asr = "—"
    @Published var latency = "—"
    @Published var jev = "—"
    @Published var busy = false
    @Published var vad = ""
    private let io = AudioIO()
    private let worker = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let writeQueue = DispatchQueue(label:"voice.write")
    private var request = 0
    private var epoch = 0
    private var revision = 0
    private var closed = false
    private var waiting = false

    init() {
        io.onPCM = { [weak self] data in
            guard let self, self.listening else { return }
            self.meter(data)
            self.send(["event":"pcm","pcm":data.base64EncodedString()])
        }
        io.onFailure = { [weak self] message in
            self?.end()
            self?.error = message
        }
        startServer()
    }

    private func meter(_ data: Data) {
        let level = data.withUnsafeBytes { raw -> Double in
            var sum = 0.0
            for i in stride(from: 0, to: raw.count-1, by: 12) {
                let sample = Double(raw.loadUnaligned(fromByteOffset:i,as:Int16.self))/32768.0
                sum += sample*sample
            }
            return min(1,sqrt(sum/Double(max(1, raw.count/12)))*9)
        }
        volume = max(volume * 0.78, level)
    }

    private func startServer() {
        guard let root = Bundle.main.object(forInfoDictionaryKey:"ProjectRoot") as? String else {
            error = "找不到项目目录"; return
        }
        worker.currentDirectoryURL = URL(fileURLWithPath:root)
        worker.executableURL = URL(fileURLWithPath:root+"/.venv/bin/python")
        worker.arguments = ["-u","-m","backend.server"]
        var env = ProcessInfo.processInfo.environment.filter {
            ["HOME","TMPDIR","PATH","USER","LANG","LC_ALL","LOGNAME","SSL_CERT_FILE"].contains($0.key)
        }
        env["HF_HUB_OFFLINE"] = "1"
        env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        env["TOKENIZERS_PARALLELISM"] = "false"
        env["PYTHONUTF8"] = "1"
        worker.environment = env
        worker.standardInput = input
        worker.standardOutput = output
        worker.standardError = FileHandle.standardError
        worker.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self, !self.closed else { return }
                self.io.stop()
                self.listening = false
                self.ready = false
                self.busy = false
                self.state = "服务未运行"
                if self.error.isEmpty { self.error = "语音服务已退出，请重新打开应用。" }
            }
        }
        do { try worker.run() } catch {
            self.error = "无法启动本地服务，请检查项目路径。"
            return
        }
        let handle = output.fileHandleForReading
        DispatchQueue.global(qos:.userInitiated).async { [weak self] in
            var pending = Data()
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { return }
                pending.append(chunk)
                while let pos = pending.firstIndex(of:10) {
                    let line = pending.prefix(upTo:pos)
                    if let msg = try? JSONSerialization.jsonObject(with:line) as? [String:Any] {
                        DispatchQueue.main.async { self?.receive(msg) }
                    }
                    pending.removeSubrange(...pos)
                }
            }
        }
    }

    private func receive(_ msg: [String:Any]) {
        guard !closed, let event = msg["event"] as? String else { return }
        if !["ready","fatal"].contains(event), (msg["revision"] as? Int ?? 0) != revision { return }
        let text = msg["text"] as? String ?? ""
        let id = msg["id"] as? Int ?? 0
        switch event {
        case "ready":
            ready = true
            vad = msg["vad"] as? String ?? ""
            selectSpeaker(speaker)
            if UserDefaults.standard.bool(forKey:"useTerminalDeepSeek") { useTerminal() }
        case "mode":
            configuring = false
            let terminal = msg["terminal"] as? Bool ?? false
            let enabled = msg["cloud"] as? Bool ?? false
            if terminal || cloud != enabled { resetDisplay() }
            cloud = enabled
            UserDefaults.standard.set(terminal,forKey:"useTerminalDeepSeek")
        case "state":
            state = text
            busy = !["正在听","准备就绪"].contains(text)
            if !busy && !listening { volume = 0 }
        case "draft": caption = text
        case "user": messages.append(Message(turn:id,user:true,text:text))
        case "delta":
            if messages.last?.turn == id && messages.last?.user == false {
                messages[messages.count-1].text += text
            } else { messages.append(Message(turn:id,user:false,text:text)) }
        case "interrupted":
            if let idx = messages.lastIndex(where:{ $0.turn == id && !$0.user }) {
                messages[idx].cut = true
            }
        case "pause": io.pause()
        case "resume": io.resume()
        case "clear":
            epoch = id
            io.clear()
        case "audio":
            guard id == epoch, let raw = msg["pcm"] as? String,
                  let pcm = Data(base64Encoded:raw), let rate = msg["rate"] as? Int,
                  let seq = msg["seq"] as? Int else { return }
            if !listening { meter(pcm) }
            io.play(pcm,rate:rate) { [weak self] in
                self?.send(["event":"played","id":id,"seq":seq])
            }
        case "latency": latency = "\(msg["ms"] as? Int ?? 0) ms"
        case "decision":
            asr = "\(msg["ms"] as? Int ?? 0) ms"
            jev = String(format:"%.0f%%",(msg["score"] as? Double ?? 0)*100)
        case "error","fatal": error = text
        default: break
        }
    }

    private func send(_ msg: [String:Any]) {
        var payload = msg
        if let kind = msg["event"] as? String, !["pcm","played","speaker"].contains(kind) {
            revision += 1
            payload["revision"] = revision
        }
        guard worker.isRunning, var data = try? JSONSerialization.data(withJSONObject:payload) else { return }
        data.append(10)
        let h = input.fileHandleForWriting
        let packet = data
        writeQueue.async { try? h.write(contentsOf:packet) }
    }

    func useTerminal() {
        end()
        configuring = true
        error = ""
        send(["event":"terminal_key"])
    }
    func setKey(_ key: String) {
        end()
        resetDisplay()
        configuring = true
        send(["event":"key","key":key])
    }

    func toggle() {
        if listening || waiting { end(); return }
        guard ready else { return }
        error = ""
        waiting = true
        request += 1
        let token = request
        AVCaptureDevice.requestAccess(for:.audio) { [weak self] granted in
            DispatchQueue.main.async {
                guard let self, self.request == token, !self.closed else { return }
                self.waiting = false
                guard granted else {
                    self.error = "请在系统设置 → 隐私与安全性 → 麦克风中允许「小澜」访问。"
                    return
                }
                do {
                    self.stop()
                    try self.io.start()
                    self.echoCancellation = self.io.echoCancellation
                    self.listening = true
                    self.send(["event":"listen","enabled":true])
                } catch {
                    self.end()
                    self.error = "麦克风启动失败，请检查系统声音的输入和输出设备（错误 \((error as NSError).code)）。"
                }
            }
        }
    }

    func stop() {
        io.clear()
        send(["event":"stop"])
    }
    func end() {
        request += 1
        waiting = false
        listening = false
        volume = 0
        io.stop()
        send(["event":"listen","enabled":false])
    }
    func close() {
        closed = true
        io.stop()
        try? input.fileHandleForWriting.close()
        if worker.isRunning { worker.terminate() }
    }
    private func resetDisplay() {
        messages.removeAll()
        asr = "—"; latency = "—"; jev = "—"; error = ""
    }
    func reset() {
        io.clear()
        resetDisplay()
        send(["event":"reset"])
    }
    func preview() {
        error = ""
        io.clear()
        send(["event":"preview"])
    }
    func submit(_ value:String) {
        let text = String(value.trimmingCharacters(in:.whitespacesAndNewlines).prefix(500))
        guard !text.isEmpty else { return }
        error = ""
        io.clear()
        send(["event":"text","text":text])
    }
}
