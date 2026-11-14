import React, { useState, useRef, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { AlignLeft, FileText } from 'lucide-react';

const CitationTooltip = ({ citationId, sourceData }) => {
    const [isHovered, setIsHovered] = useState(false);
    const [coords, setCoords] = useState(null);
    const spanRef = useRef(null);
    const timeoutRef = useRef(null);

    const updateCoords = () => {
        if (spanRef.current) {
            const rect = spanRef.current.getBoundingClientRect();
            // Check if there is enough space above; if not, show below
            const showBelow = rect.top < 150; 
            setCoords({
                top: showBelow ? rect.bottom + 8 : rect.top - 8,
                left: rect.left + rect.width / 2,
                showBelow
            });
        }
    };

    const handleMouseEnter = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    updateCoords();
    setIsHovered(true);
    };

    const handleMouseLeave = () => {
        timeoutRef.current = setTimeout(() => {
            setIsHovered(false);
        }, 250); // 250ms grace period to move the mouse
    };

    // const handleMouseEnter = () => {
    //     updateCoords();
    //     setIsHovered(true);
    // };

    // Hide tooltip when the user scrolls to keep it from floating away
    useEffect(() => {
        const handleScroll = () => {
            if (isHovered) setIsHovered(false);
        };
        if (isHovered) {
            window.addEventListener('scroll', handleScroll, true);
            window.addEventListener('resize', handleScroll);
        }
        return () => {
            window.removeEventListener('scroll', handleScroll, true);
            window.removeEventListener('resize', handleScroll);
        };
    }, [isHovered]);

    if (!sourceData) {
        return (
            <span className="inline-flex items-center justify-center px-1.5 py-0.5 rounded-md text-xs font-semibold bg-gray-100 text-gray-700 mx-1 cursor-not-allowed border border-gray-200">
                [Source {citationId}]
            </span>
        );
    }

    const { doc_number, sop_title, version, section_id, section_title, pages } = sourceData;

    // The Tooltip DOM structure detached via Portal
    const tooltipContent = (
        <div
            className="fixed w-72 bg-white rounded-xl shadow-2xl z-[99999] border border-indigo-200 text-left"
            style={{
                top: coords?.top,
                left: coords?.left,
                transform: coords?.showBelow ? 'translate(-50%, 0)' : 'translate(-50%, -100%)',
                animation: coords?.showBelow ? 'portalFadeInDown 0.2s ease-out' : 'portalFadeInUp 0.2s ease-out'
            }}
        >
            <div className="p-4 space-y-3">
                <div className="flex items-start justify-between gap-2">
                    <h4 className="font-bold text-gray-800 text-sm leading-tight m-0">
                        {sop_title || "Unknown SOP"}
                    </h4>
                    <div className="flex flex-col gap-1 items-end shrink-0">
                        <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-600 border border-slate-200 uppercase tracking-wider select-text cursor-text">
                            {doc_number || "Unknown Doc"}
                        </span>
                        {version && version !== "N/A" && (
                            <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-blue-50 text-blue-600 border border-blue-100 uppercase tracking-wider">
                                v{version}
                            </span>
                        )}
                    </div>
                </div>
                
                <div className="space-y-2 text-xs text-gray-600 bg-gray-50 rounded-lg p-2.5 border border-gray-100 m-0">
                    <div className="flex items-start gap-2">
                        <AlignLeft size={14} className="text-indigo-400 mt-0.5 shrink-0" />
                        <span className="m-0 leading-tight">
                            <strong className="text-gray-700">Sec {section_id || "N/A"}:</strong> {section_title || "Unknown Section"}
                        </span>
                    </div>
                    
                    <div className="flex items-center gap-2">
                        <FileText size={14} className="text-blue-400 shrink-0" />
                        <span className="m-0 leading-tight">
                            <strong className="text-gray-700">Pages:</strong> {pages || "?"}
                        </span>
                    </div>
                </div>
            </div>
            
            {/* Dynamic Arrow (Points Up or Down based on space) */}
            {coords?.showBelow ? (
                <>
                    <div className="absolute bottom-full left-1/2 -translate-x-1/2 border-4 border-transparent border-b-indigo-200"></div>
                    <div className="absolute bottom-full left-1/2 -translate-x-1/2 -mb-[2px] border-4 border-transparent border-b-white"></div>
                </>
            ) : (
                <>
                    <div className="absolute top-full left-1/2 -translate-x-1/2 -mt-px border-4 border-transparent border-t-indigo-200"></div>
                    <div className="absolute top-full left-1/2 -translate-x-1/2 -mt-[2px] border-4 border-transparent border-t-white"></div>
                </>
            )}
        </div>
    );

    return (
        <span
            ref={spanRef}
            className="relative inline-block mx-1 group"
            onMouseEnter={handleMouseEnter}
            onMouseLeave={handleMouseLeave}
        >
            <span className="inline-flex items-center justify-center px-2 py-0.5 rounded-md text-[13px] font-medium bg-indigo-100 text-indigo-700 cursor-pointer hover:bg-indigo-200 transition-colors border border-indigo-200 shadow-sm no-underline hover:no-underline">
                [Source {citationId}]
            </span>
            
            {/* Render the detached UI directly to the Body */}
            {isHovered && coords && createPortal(tooltipContent, document.body)}

            <style>{`
                @keyframes portalFadeInUp {
                    from { opacity: 0; transform: translate(-50%, calc(-100% + 10px)); }
                    to { opacity: 1; transform: translate(-50%, -100%); }
                }
                @keyframes portalFadeInDown {
                    from { opacity: 0; transform: translate(-50%, -10px); }
                    to { opacity: 1; transform: translate(-50%, 0); }
                }
            `}</style>
        </span>
    );
};

export default CitationTooltip;
// import React, { useState } from 'react';
// import { Hash, AlignLeft, FileText, BookOpen } from 'lucide-react';

// const CitationTooltip = ({ citationId, sourceData }) => {
//     const [isHovered, setIsHovered] = useState(false);

//     if (!sourceData) {
//         return (
//             <span className="inline-flex items-center justify-center px-1.5 py-0.5 rounded-md text-xs font-semibold bg-gray-100 text-gray-700 mx-1 cursor-not-allowed border border-gray-200">
//                 [Source {citationId}]
//             </span>
//         );
//     }

//     const { doc_number, sop_title, version, section_id, section_title, pages } = sourceData;

//     return (
//         <span 
//             className="relative inline-block mx-1 group z-10"
//             onMouseEnter={() => setIsHovered(true)}
//             onMouseLeave={() => setIsHovered(false)}
//         >
//             <span className="inline-flex items-center justify-center px-2 py-0.5 rounded-md text-[13px] font-medium bg-indigo-100 text-indigo-700 cursor-pointer hover:bg-indigo-200 transition-colors border border-indigo-200 shadow-sm no-underline hover:no-underline">
//                 [Source {citationId}]
//             </span>
            
//             {isHovered && (
//                 <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 w-72 bg-white rounded-xl shadow-xl z-50 border border-indigo-100 select-none text-left" style={{ animation: 'fadeInUp 0.2s ease-out' }}>
//                     <div className="p-4 space-y-3">
//                         <div className="flex items-start justify-between gap-2">
//                             <h4 className="font-bold text-gray-800 text-sm leading-tight m-0">
//                                 {sop_title || "Unknown SOP"}
//                             </h4>
//                             <span className="shrink-0 inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-600 border border-slate-200 uppercase tracking-wider">
//                                 {doc_number || "Unknown Doc"}
//                             </span>
//                             {version && version !== "N/A" && (
//                                 <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-blue-50 text-blue-600 border border-blue-100 uppercase tracking-wider">
//                                     v{version}
//                                 </span>
//                             )}
//                         </div>
                        
//                         <div className="space-y-2 text-xs text-gray-600 bg-gray-50 rounded-lg p-2.5 border border-gray-100 m-0">
//                             <div className="flex items-start gap-2">
//                                 <AlignLeft size={14} className="text-indigo-400 mt-0.5 shrink-0" />
//                                 <span className="m-0 leading-tight">
//                                     <strong className="text-gray-700">Sec {section_id || "N/A"}:</strong> {section_title || "Unknown Section"}
//                                 </span>
//                             </div>
                            
//                             <div className="flex items-center gap-2">
//                                 <FileText size={14} className="text-blue-400 shrink-0" />
//                                 <span className="m-0 leading-tight">
//                                     <strong className="text-gray-700">Pages:</strong> {pages || "?"}
//                                 </span>
//                             </div>
//                         </div>
//                     </div>
                    
//                     {/* Arrow pointing down */}
//                     <div className="absolute top-full left-1/2 -translate-x-1/2 -mt-px border-4 border-transparent border-t-indigo-100"></div>
//                     <div className="absolute top-full left-1/2 -translate-x-1/2 -mt-[2px] border-4 border-transparent border-t-white"></div>
//                 </div>
//             )}
//             <style>{`
//                 @keyframes fadeInUp {
//                     from { opacity: 0; transform: translate(-50%, 10px); }
//                     to { opacity: 1; transform: translate(-50%, 0); }
//                 }
//             `}</style>
//         </span>
//     );
// };

// export default CitationTooltip;
