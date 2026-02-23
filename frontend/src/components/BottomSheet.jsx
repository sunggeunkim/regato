import { useState, useEffect, useRef } from "react";

const DEFAULT_HEIGHT_RATIO = 0.6;
const MIN_HEIGHT = 200;
const MAX_HEIGHT_RATIO = 0.85;
const DISMISS_THRESHOLD = 100;

export default function BottomSheet({ isOpen, onClose, title, children }) {
  const [height, setHeight] = useState(window.innerHeight * DEFAULT_HEIGHT_RATIO);
  const [isDragging, setIsDragging] = useState(false);
  const dragStartY = useRef(0);
  const dragStartHeight = useRef(0);

  // Reset height on each open
  useEffect(() => {
    if (isOpen) {
      setHeight(window.innerHeight * DEFAULT_HEIGHT_RATIO);
    }
  }, [isOpen]);

  // Body scroll lock
  useEffect(() => {
    if (isOpen) {
      document.body.style.overflow = "hidden";
      return () => {
        document.body.style.overflow = "";
      };
    }
  }, [isOpen]);

  // Drag gesture via window-level listeners
  useEffect(() => {
    if (!isDragging) return;

    const onMove = (e) => {
      const clientY = e.touches ? e.touches[0].clientY : e.clientY;
      const delta = dragStartY.current - clientY;
      const maxHeight = window.innerHeight * MAX_HEIGHT_RATIO;
      const newHeight = Math.max(MIN_HEIGHT, Math.min(maxHeight, dragStartHeight.current + delta));
      setHeight(newHeight);
    };

    const onEnd = (e) => {
      const clientY = e.changedTouches ? e.changedTouches[0].clientY : e.clientY;
      const delta = dragStartY.current - clientY;
      const finalHeight = dragStartHeight.current + delta;

      setIsDragging(false);

      // Dismiss if dragged below threshold
      if (finalHeight < MIN_HEIGHT - DISMISS_THRESHOLD) {
        onClose();
      }
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onEnd);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onEnd);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onEnd);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onEnd);
    };
  }, [isDragging, onClose]);

  const handleDragStart = (e) => {
    const clientY = e.touches ? e.touches[0].clientY : e.clientY;
    dragStartY.current = clientY;
    dragStartHeight.current = height;
    setIsDragging(true);
  };

  if (!isOpen) return null;

  return (
    <>
      {/* Backdrop */}
      <div
        className="fixed inset-0 z-40 bg-black/20"
        onClick={onClose}
      />

      {/* Sheet */}
      <div
        className={`fixed bottom-0 left-0 right-0 z-50 bg-white rounded-t-2xl shadow-lg flex flex-col ${
          isDragging ? "" : "transition-all duration-300 ease-out"
        }`}
        style={{ height: `${height}px` }}
      >
        {/* Drag handle */}
        <div
          className="flex justify-center pt-3 pb-2 cursor-grab active:cursor-grabbing touch-none"
          onMouseDown={handleDragStart}
          onTouchStart={handleDragStart}
        >
          <div className="w-10 h-1 bg-gray-300 rounded-full" />
        </div>

        {/* Header */}
        <div className="flex items-center justify-between px-4 pb-2">
          <h5 className="text-sm font-medium text-gray-700">{title}</h5>
          <button
            onClick={onClose}
            className="text-sm text-gray-500 hover:text-gray-700"
          >
            Close
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto px-4 pb-4">
          {children}
        </div>
      </div>
    </>
  );
}
