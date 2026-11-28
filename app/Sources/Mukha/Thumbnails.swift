import AppKit
import ImageIO

/// Decodes JPEG/RAW via ImageIO (system RAW support) and caches results.
enum Thumbnails {
    private static let cache = NSCache<NSString, NSImage>()

    static func image(path: String, maxSize: Int) -> NSImage? {
        let key = "\(path)#\(maxSize)" as NSString
        if let c = cache.object(forKey: key) { return c }
        guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil) else { return nil }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxSize]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        let img = NSImage(cgImage: cg, size: .zero)
        cache.setObject(img, forKey: key)
        return img
    }

    /// Square crop around a face rect (normalized), padded so the whole head shows.
    static func faceCrop(path: String, rect: CGRect) -> NSImage? {
        guard let img = image(path: path, maxSize: 1600), let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        let W = CGFloat(cg.width), H = CGFloat(cg.height)
        let cx = (rect.midX) * W, cy = (rect.midY) * H
        let side = max(rect.width * W, rect.height * H) * 1.8
        let r = CGRect(x: cx - side/2, y: cy - side/2, width: side, height: side).intersection(CGRect(x: 0, y: 0, width: W, height: H))
        guard let c = cg.cropping(to: r) else { return nil }
        return NSImage(cgImage: c, size: .zero)
    }
}
