import { useRef, useEffect } from "react";

export default function VideoPreview({ src, poster }) {
  const videoRef = useRef(null);
  const savedTimeRef = useRef(0);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    // Continuously track current playback position
    const handleTimeUpdate = () => {
      savedTimeRef.current = video.currentTime;
    };

    // Restore saved time when new video loads
    const handleLoadedMetadata = () => {
      if (savedTimeRef.current > 0 && savedTimeRef.current < video.duration) {
        video.currentTime = savedTimeRef.current;
      }
    };

    video.addEventListener('timeupdate', handleTimeUpdate);
    video.addEventListener('loadedmetadata', handleLoadedMetadata);

    return () => {
      video.removeEventListener('timeupdate', handleTimeUpdate);
      video.removeEventListener('loadedmetadata', handleLoadedMetadata);
    };
  }, [src]);

  return (
    <div className="bg-black aspect-[9/16] flex items-center justify-center">
      <video
        ref={videoRef}
        src={src}
        poster={poster || undefined}
        controls
        // `metadata` is how a video with nothing else to show paints its first
        // frame, and it is expensive: measured in headless Chrome, a page of
        // twenty cards pulled about 6 MB of each clip - 122 MB - because the
        // browser asks for the whole file and reads until it has buffered
        // enough. A clip with a poster already has its first frame as a 23 KB
        // JPEG, so it asks for no video at all until somebody presses play.
        preload={poster ? "none" : "metadata"}
        className="w-full h-full object-contain"
      />
    </div>
  );
}
