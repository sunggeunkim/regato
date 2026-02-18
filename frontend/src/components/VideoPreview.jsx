import { useRef, useEffect } from "react";

export default function VideoPreview({ src }) {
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
        controls
        preload="metadata"
        className="w-full h-full object-contain"
      />
    </div>
  );
}
