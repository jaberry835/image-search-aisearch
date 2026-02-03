import { useState } from "react";
import { Gallery } from "react-grid-gallery";

import styles from "./SearhcResults.module.css";

interface SearchResult {
    score: number;
    url: string;
    description?: string;
}

interface Props {
    images: string[];
    results?: SearchResult[];
}

export const SearchResults = ({ images, results }: Props) => {
    const [selectedImage, setSelectedImage] = useState<number | null>(null);

    const galleryImages = images.map((val, idx) => ({
        src: val,
        width: 128,
        height: 128,
        caption: results?.[idx]?.description,
        customOverlay: results?.[idx]?.description ? (
            <div className={styles.overlay}>
                <div className={styles.score}>
                    Score: {results[idx].score.toFixed(3)}
                </div>
            </div>
        ) : undefined
    }));

    const handleClick = (index: number) => {
        setSelectedImage(index);
    };

    const handleClose = () => {
        setSelectedImage(null);
    };

    const handlePrev = () => {
        if (selectedImage !== null && selectedImage > 0) {
            setSelectedImage(selectedImage - 1);
        }
    };

    const handleNext = () => {
        if (selectedImage !== null && selectedImage < images.length - 1) {
            setSelectedImage(selectedImage + 1);
        }
    };

    // Extract filename from URL
    const getFilename = (url: string) => {
        try {
            const decoded = decodeURIComponent(url);
            const parts = decoded.split('/');
            return parts[parts.length - 1];
        } catch {
            return url;
        }
    };

    return (
        <div className={styles.container}>
            <Gallery 
                images={galleryImages} 
                enableImageSelection={false}
                onClick={handleClick}
            />
            
            {/* Lightbox Modal */}
            {selectedImage !== null && (
                <div className={styles.lightboxOverlay} onClick={handleClose}>
                    <div className={styles.lightboxContent} onClick={(e) => e.stopPropagation()}>
                        <button className={styles.closeButton} onClick={handleClose}>×</button>
                        
                        <div className={styles.lightboxBody}>
                            <div className={styles.imageContainer}>
                                {selectedImage > 0 && (
                                    <button className={styles.navButton + ' ' + styles.prevButton} onClick={handlePrev}>‹</button>
                                )}
                                <img 
                                    src={images[selectedImage]} 
                                    alt={results?.[selectedImage]?.description || 'Search result'} 
                                    className={styles.lightboxImage}
                                />
                                {selectedImage < images.length - 1 && (
                                    <button className={styles.navButton + ' ' + styles.nextButton} onClick={handleNext}>›</button>
                                )}
                            </div>
                            
                            <div className={styles.detailsPanel}>
                                <h3>Image Details</h3>
                                
                                <div className={styles.detailSection}>
                                    <label>Filename</label>
                                    <p>{getFilename(images[selectedImage])}</p>
                                </div>
                                
                                <div className={styles.detailSection}>
                                    <label>Similarity Score</label>
                                    <p className={styles.scoreValue}>{results?.[selectedImage]?.score.toFixed(4)}</p>
                                </div>
                                
                                {results?.[selectedImage]?.description && (
                                    <div className={styles.detailSection}>
                                        <label>AI-Generated Description</label>
                                        <p className={styles.description}>{results[selectedImage].description}</p>
                                    </div>
                                )}
                                
                                <div className={styles.detailSection}>
                                    <label>Result Position</label>
                                    <p>{selectedImage + 1} of {images.length}</p>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};