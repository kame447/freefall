"""Turn screenshot text into labelled centre points on the Mac."""
import json

from ..redact import redact


def labels(frame):
    import objc
    import Vision
    import Quartz
    from Foundation import NSData, NSDictionary

    with objc.autorelease_pool():
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setRecognitionLanguages_(["ja-JP", "en-US"])
        request.setUsesLanguageCorrection_(False)
        data = NSData.dataWithBytes_length_(frame.jpeg, len(frame.jpeg))
        source = Quartz.CGImageSourceCreateWithData(data, None)
        image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None) if source else None
        if image is None:
            raise ValueError("Invalid frame")
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, NSDictionary.dictionary())
        ok, _ = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError("Vision could not read this frame")
        entries = []
        for obs in request.results() or []:
            candidates = obs.topCandidates_(1)
            if not candidates or candidates[0].confidence() < 0.3:
                continue
            text = redact(str(candidates[0].string()).strip())
            if not text or "[redacted]" in text:
                continue
            box = obs.boundingBox()
            x = round((box.origin.x + box.size.width / 2) * frame.width)
            y = round((1 - box.origin.y - box.size.height / 2) * frame.height)
            if 0 <= x < frame.width and 0 <= y < frame.height:
                entries.append((x, y, text[:100]))
            if len(entries) == 96:
                break
        return entries


def describe(frame):
    return json.dumps(labels(frame), ensure_ascii=False)
