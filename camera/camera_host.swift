import Accelerate
import AVFoundation
import CoreVideo
import Darwin
import Foundation

let width = 480
let height = 360

final class FrameOutput: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private var scaled = Data(count: width * height * 4)
    private var rgb = Data(count: width * height * 3)

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pixelBuffer) else { return }
        let fullWidth = CVPixelBufferGetWidth(pixelBuffer)
        let fullHeight = CVPixelBufferGetHeight(pixelBuffer)
        let stride = CVPixelBufferGetBytesPerRow(pixelBuffer)
        let cropWidth = min(fullWidth, fullHeight * 4 / 3)
        let cropHeight = min(fullHeight, fullWidth * 3 / 4)
        let offset = (fullHeight - cropHeight) / 2 * stride + (fullWidth - cropWidth) / 2 * 4
        var crop = vImage_Buffer(data: base + offset, height: vImagePixelCount(cropHeight),
                                 width: vImagePixelCount(cropWidth), rowBytes: stride)
        let status = scaled.withUnsafeMutableBytes { scaledBytes in
            rgb.withUnsafeMutableBytes { colorBytes in
                var intermediate = vImage_Buffer(data: scaledBytes.baseAddress,
                    height: vImagePixelCount(height), width: vImagePixelCount(width), rowBytes: width * 4)
                var destination = vImage_Buffer(data: colorBytes.baseAddress,
                    height: vImagePixelCount(height), width: vImagePixelCount(width), rowBytes: width * 3)
                let result = vImageScale_ARGB8888(&crop, &intermediate, nil, vImage_Flags(kvImageNoFlags))
                if result != kvImageNoError { return result }
                return vImageConvert_BGRA8888toRGB888(&intermediate, &destination, vImage_Flags(kvImageNoFlags))
            }
        }
        guard status == kvImageNoError else { return }
        do {
            try FileHandle.standardOutput.write(contentsOf: rgb)
        } catch {
            exit(0)
        }
    }
}

let index = Int(CommandLine.arguments.dropFirst().first ?? "0") ?? -1
guard index >= 0 else { exit(12) }
let session = AVCaptureSession()
let sink = FrameOutput()
let sessionQueue = DispatchQueue(label: "org.winterparticles.camera.session")
let captureQueue = DispatchQueue(label: "org.winterparticles.camera.frames")
let parent = getppid()

func startCapture() {
    sessionQueue.async {
        let available = AVCaptureDevice.devices(for: .video)
        guard available.indices.contains(index) else { exit(12) }
        let device = index == 0 ? AVCaptureDevice.default(for: .video) ?? available[0] : available[index]
        guard let input = try? AVCaptureDeviceInput(device: device), session.canAddInput(input) else { exit(13) }
        session.beginConfiguration()
        if session.canSetSessionPreset(.vga640x480) {
            session.sessionPreset = .vga640x480
        } else {
            session.sessionPreset = .medium
        }
        session.addInput(input)
        let output = AVCaptureVideoDataOutput()
        output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
        output.alwaysDiscardsLateVideoFrames = true
        output.setSampleBufferDelegate(sink, queue: captureQueue)
        guard session.canAddOutput(output) else { exit(13) }
        session.addOutput(output)
        session.commitConfiguration()
        session.startRunning()
        guard session.isRunning else { exit(13) }
    }
}

let heartbeat = DispatchSource.makeTimerSource(queue: DispatchQueue.global())
heartbeat.schedule(deadline: .now() + 1, repeating: .seconds(1))
heartbeat.setEventHandler {
    if getppid() != parent { exit(0) }
}
heartbeat.resume()

switch AVCaptureDevice.authorizationStatus(for: .video) {
case .authorized: startCapture()
case .notDetermined:
    AVCaptureDevice.requestAccess(for: .video) { allowed in
        if allowed { startCapture() } else { exit(11) }
    }
case .restricted, .denied: exit(11)
@unknown default: exit(11)
}

RunLoop.main.run()
