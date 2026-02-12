export default function VideoPreview({ src }) {
  return (
    <div className="bg-black aspect-[9/16] flex items-center justify-center">
      <video
        src={src}
        controls
        preload="metadata"
        className="w-full h-full object-contain"
      />
    </div>
  );
}
