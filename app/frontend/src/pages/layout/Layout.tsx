import { Outlet, Link } from "react-router-dom";
import { SearchBar } from "../../components/SearchBar";
import { SearchResults } from "../../components/SearchResults";
import { useState, useEffect } from "react";

import github from "../../assets/github.svg";

import styles from "./Layout.module.css";

interface SearchResult {
    score: number;
    url: string;
    description?: string;
}

interface IndexInfo {
    indexes: string[];
    current: string;
}

async function callSearch(text: string, indexName?: string): Promise<SearchResult[]> {
    const body: Record<string, unknown> = { search: text };
    if (indexName) {
        body.index = indexName;
    }
    const response = await fetch("/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
    });
    return await response.json();
}

async function getIndexes(): Promise<IndexInfo> {
    const response = await fetch("/indexes");
    return await response.json();
}

async function switchIndex(indexName: string): Promise<void> {
    await fetch("/indexes/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ index: indexName })
    });
}

const Layout = () => {
    const [images, setImages] = useState<string[]>([]);
    const [results, setResults] = useState<SearchResult[]>([]);
    const [indexes, setIndexes] = useState<string[]>([]);
    const [currentIndex, setCurrentIndex] = useState<string>("");
    const [showDescriptions, setShowDescriptions] = useState<boolean>(true);

    useEffect(() => {
        // Load available indexes on mount
        getIndexes().then(info => {
            setIndexes(info.indexes);
            setCurrentIndex(info.current);
        }).catch(console.error);
    }, []);

    const search = async (text: string) => {
        const response = await callSearch(text, currentIndex);
        setResults(response);
        const images = response.map(result => result.url);
        setImages(images);
    };

    const handleIndexChange = async (e: React.ChangeEvent<HTMLSelectElement>) => {
        const newIndex = e.target.value;
        setCurrentIndex(newIndex);
        await switchIndex(newIndex);
        // Clear results when switching
        setImages([]);
        setResults([]);
    };

    const getIndexLabel = (indexName: string): string => {
        if (indexName.endsWith("-native")) return "Native (Multimodal)";
        if (indexName.endsWith("-twostage")) return "Two-Stage (Caption→Embed)";
        return indexName;
    };
    return (
        <div className={styles.layout}>
            <header className={styles.header} role={"banner"}>
                <div className={styles.headerContainer}>
                    <Link to="/" className={styles.headerTitleContainer}>
                        <h3 className={styles.headerTitle}>Image Search | Sample</h3>
                    </Link>
                    <nav>
                        <ul className={styles.headerNavList}>
                            <li className={styles.headerNavLeftMargin}>
                                <a href="https://github.com/mattgotteiner/AI-Chat-App-Hack-Vision" target={"_blank"} title="Github repository link">
                                    <img
                                        src={github}
                                        alt="Github logo"
                                        aria-label="Link to github repository"
                                        width="20px"
                                        height="20px"
                                        className={styles.githubLogo}
                                    />
                                </a>
                            </li>
                        </ul>
                    </nav>
                    <h4 className={styles.headerRightText}>Azure AI Search + Azure AI Vision</h4>
                </div>
            </header>
            <div className={styles.container}>
                {/* Index Switcher */}
                {indexes.length > 1 && (
                    <div className={styles.indexSwitcher}>
                        <label htmlFor="index-select">Pipeline Mode: </label>
                        <select 
                            id="index-select"
                            value={currentIndex} 
                            onChange={handleIndexChange}
                            className={styles.indexSelect}
                        >
                            {indexes.map(idx => (
                                <option key={idx} value={idx}>
                                    {getIndexLabel(idx)}
                                </option>
                            ))}
                        </select>
                        {currentIndex.endsWith("-twostage") && (
                            <label className={styles.checkboxLabel}>
                                <input 
                                    type="checkbox" 
                                    checked={showDescriptions}
                                    onChange={(e) => setShowDescriptions(e.target.checked)}
                                />
                                Show AI descriptions
                            </label>
                        )}
                    </div>
                )}
                <div className={styles.searchBar}>
                    <SearchBar
                        clearOnSend={false}
                        disabled={false}
                        placeholder="Type a search query (e.g. 'sunset over mountains' or 'dog playing in park')"
                        onSend={question => search(question)}
                    />
                </div>
                <div className={styles.searchResults}>
                    <SearchResults
                        images={images}
                        results={showDescriptions ? results : undefined}
                    />
                </div>
            </div>
            <Outlet />
        </div>
    );
};

export default Layout;
