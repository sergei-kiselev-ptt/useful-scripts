#!/usr/bin/env python3
"""
Package Dependency Tree Analyzer
Vibe coded tree analyzer of Swift projects. Main goal to simplify migration to swift 6
"""

import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set, Tuple


# Color constants for visualization
class Colors:
    """Color palette for package visualization"""

    # Node colors
    MAIN_APP = "#FF6B6B"  # Red/pink for main app
    LEAF = "#90EE90"  # Light green for leaf packages
    ROOT = "#87CEEB"  # Sky blue for root packages
    INTERMEDIATE = "#E8E8E8"  # Light gray for intermediate packages
    SWIFT6 = "#9C27B0"  # Purple for Swift 6+ packages

    # Text colors
    TEXT_WHITE = "#FFFFFF"  # White text for high contrast
    TEXT_GRAY = "#666"  # Gray text for normal contrast

    # Link colors
    LINK_DEFAULT = "#999"  # Default link color
    LINK_HIGHLIGHTED = "#FF6B6B"  # Highlighted link color
    LINK_DEPENDENCY = "#4CAF50"  # Dependencies
    LINK_DEPENDENT = "#FF9800"  # Dependents


class PackageAnalyzer:
    def __init__(self, root_dir: str = "."):
        self.root_dir = Path(root_dir)
        self.packages: Dict[str, Set[str]] = {}  # package_name -> set of dependencies
        self.reverse_deps: Dict[str, Set[str]] = defaultdict(
            set
        )  # package -> packages that depend on it
        self.swift_versions: Dict[str, str] = {}  # package_name -> swift tools version
        self.migration_complexity: Dict[str, int] = {}  # package_name -> migration complexity

    def find_package_files(self) -> List[Path]:
        """Find all Package.swift files, excluding .build directories"""
        package_files = []
        for package_file in self.root_dir.glob("*/Package.swift"):
            if ".build" not in str(package_file):
                package_files.append(package_file)
        return package_files

    def parse_package_file(self, package_file: Path) -> Tuple[str, Set[str], str]:
        """Parse a Package.swift file to extract package name, local dependencies, and Swift tools version"""
        content = package_file.read_text()

        # Extract Swift tools version
        swift_version = "unknown"
        version_match = re.search(r"swift-tools-version:\s*([0-9.]+)", content)
        if version_match:
            swift_version = version_match.group(1)

        # Extract package name
        name_match = re.search(r'name:\s*"([^"]+)"', content)
        if not name_match:
            return "", set(), swift_version

        package_name = name_match.group(1)

        # Extract local path dependencies
        local_deps = set()
        path_pattern = r'\.package\s*\(\s*path:\s*"\.\.\/([^"]+)"\s*\)'
        for match in re.finditer(path_pattern, content):
            dep_name = match.group(1)
            local_deps.add(dep_name)

        return package_name, local_deps, swift_version

    def build_dependency_graph(self):
        """Build the dependency graph from all Package.swift files"""
        package_files = self.find_package_files()

        print(f"Found {len(package_files)} package files\n")

        for package_file in package_files:
            package_name, dependencies, swift_version = self.parse_package_file(
                package_file
            )
            if package_name:
                self.packages[package_name] = dependencies
                self.swift_versions[package_name] = swift_version

                # Build reverse dependency graph
                for dep in dependencies:
                    self.reverse_deps[dep].add(package_name)

        # Add main app target if src/ directory exists
        self._add_main_app_target()

        # Calculate migration complexity
        self._calculate_migration_complexity()

        print(f"Analyzed {len(self.packages)} packages\n")

    def _add_main_app_target(self):
        """Add the main app target by analyzing imports in src/ directory"""
        src_dir = self.root_dir / "src"
        if not src_dir.exists():
            return

        # Find all Swift files in src/
        swift_files = list(src_dir.rglob("*.swift"))
        if not swift_files:
            return

        # Extract imports from Swift files
        main_app_deps = set()
        for swift_file in swift_files:
            try:
                content = swift_file.read_text()
                # Find import statements
                imports = re.findall(r"^import\s+(\w+)", content, re.MULTILINE)
                for imp in imports:
                    # Only include imports that are local packages
                    if imp in self.packages:
                        main_app_deps.add(imp)
            except Exception:
                continue

        if main_app_deps:
            # Add main app as a package
            self.packages["MainApp"] = main_app_deps
            self.swift_versions["MainApp"] = "app"  # Mark as app target

            # Update reverse dependencies
            for dep in main_app_deps:
                self.reverse_deps[dep].add("MainApp")

    def _calculate_migration_complexity(self):
        """Calculate migration complexity for each package (excluding MainApp)

        Migration complexity = count of unique packages affected if this package is migrated
        This includes the package itself and all packages that transitively depend on it.
        Packages already migrated to Swift 6+ have complexity 0 and don't count as affected.
        """
        packages_to_process = set(self.packages.keys()) - {"MainApp"}

        # First, identify packages already migrated to Swift 6+
        migrated_packages = set()
        for pkg in packages_to_process:
            swift_version = self.swift_versions.get(pkg, "unknown")
            if swift_version != "unknown":
                try:
                    if float(swift_version) >= 6.0:
                        migrated_packages.add(pkg)
                except ValueError:
                    pass

        # Set complexity to 0 for already migrated packages
        for pkg in migrated_packages:
            self.migration_complexity[pkg] = 0

        # For each non-migrated package, calculate affected packages
        for pkg in packages_to_process - migrated_packages:
            affected = self._get_all_dependents(pkg, migrated_packages)
            # Complexity = size of affected packages (including the package itself)
            self.migration_complexity[pkg] = len(affected)

        # MainApp has no migration complexity
        self.migration_complexity["MainApp"] = 0

    def _get_all_dependents(self, package: str, migrated_packages: Set[str] = None) -> Set[str]:
        """Get all packages that transitively depend on this package (excluding MainApp and migrated packages)

        Returns a set including the package itself and all its transitive dependents that are not yet migrated.
        """
        if migrated_packages is None:
            migrated_packages = set()

        affected = {package}  # Start with the package itself
        to_process = [package]

        while to_process:
            current = to_process.pop()
            # Get direct dependents (excluding MainApp and already migrated packages)
            direct_dependents = self.reverse_deps.get(current, set()) - {"MainApp"} - migrated_packages

            for dependent in direct_dependents:
                if dependent not in affected:
                    affected.add(dependent)
                    to_process.append(dependent)

        return affected


    def find_leaf_packages(self) -> List[str]:
        """Find packages that no other package depends on (excluding MainApp)"""
        all_packages = set(self.packages.keys()) - {"MainApp"}  # Exclude MainApp
        packages_with_dependents = set()

        for pkg, dependents in self.reverse_deps.items():
            # Only count dependents that are not MainApp
            real_dependents = dependents - {"MainApp"}
            if real_dependents:
                packages_with_dependents.add(pkg)

        # Leaf packages are those that exist but have no dependents (excluding MainApp)
        leaf_packages = all_packages - packages_with_dependents

        return sorted(leaf_packages)

    def find_root_packages(self) -> List[str]:
        """Find packages that don't depend on any other local package"""
        root_packages = [pkg for pkg, deps in self.packages.items() if len(deps) == 0]
        return sorted(root_packages)

    def get_package_stats(self, package_name: str) -> Dict:
        """Get statistics for a specific package"""
        deps = self.packages.get(package_name, set())
        dependents = self.reverse_deps.get(package_name, set())
        swift_version = self.swift_versions.get(package_name, "unknown")
        migration_complexity = self.migration_complexity.get(package_name, 0)

        return {
            "name": package_name,
            "dependencies": sorted(deps),
            "dependency_count": len(deps),
            "dependents": sorted(dependents),
            "dependent_count": len(dependents),
            "swift_version": swift_version,
            "migration_complexity": migration_complexity,
        }

    def render_html_interactive(self, output_file: str = "package_tree.html"):
        """Render interactive HTML visualization using D3.js force-directed graph"""
        import json

        # Prepare data for D3.js
        root_packages = set(self.find_root_packages())

        # Group packages by Swift version for the filter
        version_counts = defaultdict(int)
        for version in self.swift_versions.values():
            version_counts[version] += 1

        nodes = []
        links = []

        # Create nodes
        for i, package in enumerate(sorted(self.packages.keys())):
            stats = self.get_package_stats(package)

            # Determine node type and color based on migration complexity
            if package == "MainApp":
                node_type = "app"
                color = Colors.MAIN_APP
            elif stats["migration_complexity"] == 1:
                # Packages with complexity 1 are essentially "leaf" packages
                node_type = "leaf"
                color = Colors.LEAF
            elif package in root_packages:
                node_type = "root"
                color = Colors.ROOT
            else:
                node_type = "intermediate"
                color = Colors.INTERMEDIATE

            # Override color for Swift 6 packages
            swift_version = stats["swift_version"]
            if swift_version != "app" and swift_version != "unknown":
                try:
                    if float(swift_version) >= 6.0:
                        color = Colors.SWIFT6
                except ValueError:
                    pass

            # Sort dependencies and dependents by migration complexity (descending)
            sorted_dependencies = sorted(
                stats["dependencies"],
                key=lambda dep: self.migration_complexity.get(dep, 0),
                reverse=True
            )
            sorted_dependents = sorted(
                stats["dependents"],
                key=lambda dep: self.migration_complexity.get(dep, 0),
                reverse=True
            )

            nodes.append(
                {
                    "id": package,
                    "type": node_type,
                    "color": color,
                    "dependencies": sorted_dependencies,
                    "dependents": sorted_dependents,
                    "dep_count": stats["dependency_count"],
                    "dependent_count": stats["dependent_count"],
                    "swift_version": stats["swift_version"],
                    "migration_complexity": stats["migration_complexity"],
                }
            )

        # Create links
        for package, dependencies in self.packages.items():
            for dep in dependencies:
                if dep in self.packages:  # Only local dependencies
                    links.append({"source": package, "target": dep})

        # Generate HTML with embedded D3.js visualization
        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Package Dependency Tree - Swift Migration</title>
    <script src="https://d3js.org/d3.v7.min.js"></script>
    <style>
        body {{
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
            overflow: hidden;
        }}

        #container {{
            display: flex;
            height: 100vh;
        }}

        #graph {{
            flex: 1;
            background: #fafafa;
        }}

        #sidebar {{
            width: 350px;
            background: white;
            border-left: 1px solid #ddd;
            overflow-y: auto;
            padding: 20px;
            box-shadow: -2px 0 5px rgba(0,0,0,0.1);
        }}

        #controls {{
            position: absolute;
            top: 20px;
            left: 20px;
            background: white;
            padding: 15px;
            border-radius: 8px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.15);
            z-index: 1000;
        }}

        button {{
            background: #007AFF;
            color: white;
            border: none;
            padding: 8px 16px;
            border-radius: 4px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 500;
            width: 100%;
            margin-bottom: 10px;
        }}

        button:hover {{
            background: #0056b3;
        }}

        .legend {{
            margin-top: 15px;
            padding-top: 15px;
            border-top: 1px solid #eee;
        }}

        .legend-item {{
            display: flex;
            align-items: center;
            margin: 8px 0;
            font-size: 13px;
        }}

        .legend-color {{
            width: 16px;
            height: 16px;
            border-radius: 3px;
            margin-right: 8px;
            border: 1px solid #ccc;
        }}

        h2 {{
            margin: 0 0 15px 0;
            font-size: 18px;
            color: #333;
        }}

        h3 {{
            margin: 20px 0 10px 0;
            font-size: 14px;
            color: #666;
            font-weight: 600;
        }}

        .package-name {{
            font-size: 16px;
            font-weight: 600;
            color: #007AFF;
            margin-bottom: 15px;
        }}

        .stat {{
            margin: 8px 0;
            font-size: 13px;
            color: #555;
        }}

        .stat strong {{
            color: #333;
        }}

        .package-list {{
            list-style: none;
            padding: 0;
            margin: 5px 0;
        }}

        .package-list li {{
            padding: 5px 8px;
            margin: 3px 0;
            background: #f5f5f5;
            border-radius: 4px;
            font-size: 12px;
            cursor: pointer;
        }}

        .package-list li:hover {{
            background: #e8e8e8;
        }}

        .node {{
            cursor: pointer;
            stroke: #fff;
            stroke-width: 2px;
            transition: opacity 0.3s ease;
        }}

        .node.dimmed {{
            opacity: 0.15;
        }}

        .node.highlighted {{
            stroke: {Colors.LINK_HIGHLIGHTED};
            stroke-width: 3px;
        }}

        .node.highlighted-dependency {{
            stroke: {Colors.LINK_DEPENDENCY};
            stroke-width: 3px;
        }}

        .node.highlighted-dependent {{
            stroke: {Colors.LINK_DEPENDENT};
            stroke-width: 3px;
        }}

        .link {{
            fill: none;
            stroke: {Colors.LINK_DEFAULT};
            stroke-opacity: 0.6;
            stroke-width: 1.5px;
            transition: opacity 0.3s ease;
        }}

        .link.dimmed {{
            opacity: 0.1;
        }}

        .link.highlighted {{
            stroke: {Colors.LINK_HIGHLIGHTED};
            stroke-width: 2.5px;
            stroke-opacity: 1;
        }}

        .link.highlighted-dependency {{
            stroke: {Colors.LINK_DEPENDENCY};
            stroke-width: 2.5px;
            stroke-opacity: 1;
        }}

        .link.highlighted-dependent {{
            stroke: {Colors.LINK_DEPENDENT};
            stroke-width: 2.5px;
            stroke-opacity: 1;
        }}

        .node-label {{
            font-size: 10px;
            pointer-events: none;
            user-select: none;
            transition: opacity 0.3s ease;
        }}

        .node-label.dimmed {{
            opacity: 0.15;
        }}

        .version-badge {{
            font-size: 8px;
            font-weight: bold;
            pointer-events: none;
            user-select: none;
            cursor: pointer;
            transition: opacity 0.3s ease;
        }}

        .version-badge.dimmed {{
            opacity: 0.15;
        }}

        .swift-version {{
            display: inline-block;
            background: #E3F2FD;
            color: #1976D2;
            padding: 3px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 600;
            margin-left: 8px;
        }}

        .swift-version.old {{
            background: #FFF3E0;
            color: #F57C00;
        }}

        .swift-version.current {{
            background: #E8F5E9;
            color: #388E3C;
        }}

        .swift-version.swift6 {{
            background: {Colors.SWIFT6};
            color: {Colors.TEXT_WHITE};
        }}
    </style>
</head>
<body>
    <div id="container">
        <svg id="graph"></svg>
        <div id="sidebar">
            <h2>Package Details</h2>
            <div id="package-info">
                <p style="color: #999; font-size: 13px;">Click on a package to see details</p>
            </div>
        </div>
    </div>

    <div id="controls">
        <button onclick="resetZoom()">Reset View</button>
        <div class="legend">
            <div class="legend-item">
                <div class="legend-color" style="background: {Colors.SWIFT6};"></div>
                <span>🚀 Swift 6</span>
            </div>
            <div class="legend-item">
                <div class="legend-color" style="background: {Colors.MAIN_APP};"></div>
                <span>📱 Main App</span>
            </div>
            <div class="legend-item">
                <div class="legend-color" style="background: {Colors.LEAF};"></div>
                <span>🍃 Complexity 1</span>
            </div>
            <div class="legend-item">
                <div class="legend-color" style="background: {Colors.ROOT};"></div>
                <span>🌳 Root</span>
            </div>
            <div class="legend-item">
                <div class="legend-color" style="background: {Colors.INTERMEDIATE};"></div>
                <span>Intermediate</span>
            </div>
            <div style="margin-top: 15px; padding-top: 15px; border-top: 1px solid #eee; font-size: 12px; color: #666;">
                <div style="margin-bottom: 5px; font-weight: 600;">Highlight colors:</div>
                <div class="legend-item">
                    <div class="legend-color" style="background: {Colors.LINK_DEPENDENCY};"></div>
                    <span>Dependencies</span>
                </div>
                <div class="legend-item">
                    <div class="legend-color" style="background: {Colors.LINK_DEPENDENT};"></div>
                    <span>Dependents</span>
                </div>
            </div>
        </div>
    </div>


    <script>
        const data = {{
            nodes: {json.dumps(nodes, indent=12)},
            links: {json.dumps(links, indent=12)}
        }};

        const width = window.innerWidth - 350;
        const height = window.innerHeight;

        const svg = d3.select("#graph")
            .attr("width", width)
            .attr("height", height);

        const g = svg.append("g");

        // Track the currently selected (clicked) package
        let selectedPackage = null;

        const zoom = d3.zoom()
            .scaleExtent([0.1, 4])
            .on("zoom", (event) => {{
                g.attr("transform", event.transform);
            }});

        svg.call(zoom)
            .on("click", () => {{
                selectedPackage = null;
                clearHighlight();
            }});

        const simulation = d3.forceSimulation(data.nodes)
            .force("link", d3.forceLink(data.links).id(d => d.id).distance(100))
            .force("charge", d3.forceManyBody().strength(-300))
            .force("center", d3.forceCenter(width / 2, height / 2))
            .force("collision", d3.forceCollide().radius(35))
            .alphaDecay(0.3);  // Faster convergence (default is 0.0228)

        // Run simulation silently for initial layout before rendering
        for (let i = 0; i < 100; ++i) simulation.tick();

        const link = g.append("g")
            .selectAll("path")
            .data(data.links)
            .join("path")
            .attr("class", "link")
            .attr("marker-end", "url(#arrowhead)");

        // Define arrowhead marker
        svg.append("defs").append("marker")
            .attr("id", "arrowhead")
            .attr("viewBox", "0 -5 10 10")
            .attr("refX", 25)
            .attr("refY", 0)
            .attr("markerWidth", 6)
            .attr("markerHeight", 6)
            .attr("orient", "auto")
            .append("path")
            .attr("d", "M0,-5L10,0L0,5")
            .attr("fill", "{Colors.LINK_DEFAULT}");

        const node = g.append("g")
            .selectAll("circle")
            .data(data.nodes)
            .join("circle")
            .attr("class", "node")
            .attr("r", d => {{
                // Use migration complexity to size nodes (with min/max bounds)
                if (d.migration_complexity === 0) return 20; // MainApp
                return Math.max(18, Math.min(45, 12 + Math.sqrt(d.migration_complexity) * 4));
            }})
            .attr("fill", d => d.color)
            .call(drag(simulation))
            .on("click", (event, d) => {{
                event.stopPropagation();
                selectedPackage = d;
                showPackageInfo(d);
                highlightConnections(d);
            }})
            .on("mouseover", (event, d) => {{
                if (!selectedPackage) {{
                    highlightConnections(d);
                }}
            }})
            .on("mouseout", () => {{
                if (!selectedPackage) {{
                    clearHighlight();
                }}
            }});

        const label = g.append("g")
            .selectAll("text")
            .data(data.nodes)
            .join("text")
            .attr("class", "node-label")
            .attr("text-anchor", "middle")
            .attr("dy", "-1.2em")
            .text(d => d.id);

        const versionLabel = g.append("g")
            .selectAll("text")
            .data(data.nodes)
            .join("text")
            .attr("class", "version-badge")
            .attr("text-anchor", "middle")
            .attr("dy", "0.35em")
            .attr("fill", d => {{
                if (d.swift_version === 'app') return '{Colors.TEXT_GRAY}';
                const ver = parseFloat(d.swift_version);
                if (ver >= 6.0) return '{Colors.TEXT_WHITE}';
                return '{Colors.TEXT_GRAY}';
            }})
            .text(d => d.swift_version === 'app' ? 'APP' : d.swift_version);

        // Add migration complexity badge below version
        const complexityLabel = g.append("g")
            .selectAll("text")
            .data(data.nodes.filter(d => d.migration_complexity > 0))
            .join("text")
            .attr("class", "version-badge")
            .attr("text-anchor", "middle")
            .attr("dy", "1.5em")
            .attr("fill", "#FF6B6B")
            .attr("font-weight", "bold")
            .text(d => `M:${{d.migration_complexity}}`);

        simulation.on("tick", () => {{
            link.attr("d", d => {{
                const dx = d.target.x - d.source.x;
                const dy = d.target.y - d.source.y;
                const dr = Math.sqrt(dx * dx + dy * dy);
                return `M${{d.source.x}},${{d.source.y}}A${{dr}},${{dr}} 0 0,1 ${{d.target.x}},${{d.target.y}}`;
            }});

            node
                .attr("cx", d => d.x)
                .attr("cy", d => d.y);

            label
                .attr("x", d => d.x)
                .attr("y", d => d.y);

            versionLabel
                .attr("x", d => d.x)
                .attr("y", d => d.y);

            complexityLabel
                .attr("x", d => d.x)
                .attr("y", d => d.y);
        }});

        function drag(simulation) {{
            function dragstarted(event) {{
                if (!event.active) simulation.alphaTarget(0.3).restart();
                event.subject.fx = event.subject.x;
                event.subject.fy = event.subject.y;
            }}

            function dragged(event) {{
                event.subject.fx = event.x;
                event.subject.fy = event.y;
            }}

            function dragended(event) {{
                if (!event.active) simulation.alphaTarget(0);
                event.subject.fx = null;
                event.subject.fy = null;
            }}

            return d3.drag()
                .on("start", dragstarted)
                .on("drag", dragged)
                .on("end", dragended);
        }}

        function showPackageInfo(pkg) {{
            const typeEmoji = {{
                'app': '📱',
                'leaf': '🍃',
                'root': '🌳',
                'intermediate': '📦'
            }};

            const getVersionClass = (version) => {{
                if (version === 'app') return 'current';
                const ver = parseFloat(version);
                if (ver >= 6.0) return 'swift6';
                if (ver < 5.9) return 'old';
                return '';
            }};

            const versionClass = getVersionClass(pkg.swift_version);
            const versionDisplay = pkg.swift_version === 'app' ? 'Main App Target' : `Swift ${{pkg.swift_version}}`;

            let html = `
                <div class="package-name">
                    ${{typeEmoji[pkg.type]}} ${{pkg.id}}
                    <span class="swift-version ${{versionClass}}">${{versionDisplay}}</span>
                </div>
                <div class="stat"><strong>Dependencies:</strong> ${{pkg.dep_count}}</div>
                <div class="stat"><strong>Dependents:</strong> ${{pkg.dependent_count}}</div>
                ${{pkg.migration_complexity > 0 ? `<div class="stat"><strong>Migration Complexity:</strong> ${{pkg.migration_complexity}}</div>` : ''}}
            `;

            if (pkg.dependencies.length > 0) {{
                html += '<h3>Depends on:</h3><ul class="package-list">';
                // Dependencies are already pre-sorted by complexity
                pkg.dependencies.forEach(dep => {{
                    const depNode = data.nodes.find(n => n.id === dep);
                    const complexity = depNode ? depNode.migration_complexity : 0;
                    const complexityStr = complexity > 0 ? ` (${{complexity}})` : '';
                    html += `<li onclick="focusOnPackage('${{dep}}')">${{dep}}${{complexityStr}}</li>`;
                }});
                html += '</ul>';
            }}

            if (pkg.dependents.length > 0) {{
                html += '<h3>Used by:</h3><ul class="package-list">';
                // Dependents are already pre-sorted by complexity
                pkg.dependents.forEach(dep => {{
                    const depNode = data.nodes.find(n => n.id === dep);
                    const complexity = depNode ? depNode.migration_complexity : 0;
                    const complexityStr = complexity > 0 ? ` (${{complexity}})` : '';
                    html += `<li onclick="focusOnPackage('${{dep}}')">${{dep}}${{complexityStr}}</li>`;
                }});
                html += '</ul>';
            }}

            document.getElementById('package-info').innerHTML = html;
        }}

        function highlightConnections(pkg) {{
            const dependencies = new Set(pkg.dependencies);
            const dependents = new Set(pkg.dependents);
            const relatedNodes = new Set([pkg.id, ...dependencies, ...dependents]);

            // Dim unrelated nodes
            node.classed("dimmed", d => !relatedNodes.has(d.id));
            label.classed("dimmed", d => !relatedNodes.has(d.id));
            versionLabel.classed("dimmed", d => !relatedNodes.has(d.id));
            complexityLabel.classed("dimmed", d => !relatedNodes.has(d.id));

            // Highlight the selected node itself
            node.classed("highlighted", d => d.id === pkg.id);

            // Highlight dependencies (green) and dependents (orange)
            node.classed("highlighted-dependency", d => dependencies.has(d.id));
            node.classed("highlighted-dependent", d => dependents.has(d.id));

            // Clear previous link highlights
            link.classed("highlighted", false);
            link.classed("highlighted-dependency", false);
            link.classed("highlighted-dependent", false);
            link.classed("dimmed", false);

            // Dim unrelated links
            link.classed("dimmed", d =>
                !((d.source.id === pkg.id && dependencies.has(d.target.id)) ||
                  (d.target.id === pkg.id && dependents.has(d.source.id)))
            );

            // Highlight links with direction-specific colors
            link.classed("highlighted-dependency", d =>
                d.source.id === pkg.id && dependencies.has(d.target.id)
            );
            link.classed("highlighted-dependent", d =>
                d.target.id === pkg.id && dependents.has(d.source.id)
            );
        }}

        function clearHighlight() {{
            node.classed("highlighted", false);
            node.classed("highlighted-dependency", false);
            node.classed("highlighted-dependent", false);
            node.classed("dimmed", false);
            link.classed("highlighted", false);
            link.classed("highlighted-dependency", false);
            link.classed("highlighted-dependent", false);
            link.classed("dimmed", false);
            label.classed("dimmed", false);
            versionLabel.classed("dimmed", false);
            complexityLabel.classed("dimmed", false);
        }}

        function focusOnPackage(packageName) {{
            const pkg = data.nodes.find(n => n.id === packageName);
            if (pkg) {{
                selectedPackage = pkg;
                showPackageInfo(pkg);
                highlightConnections(pkg);

                // Zoom to package
                const scale = 1.5;
                const x = -pkg.x * scale + width / 2;
                const y = -pkg.y * scale + height / 2;

                svg.transition()
                    .duration(750)
                    .call(zoom.transform, d3.zoomIdentity.translate(x, y).scale(scale));
            }}
        }}

        function resetZoom() {{
            selectedPackage = null;
            svg.transition()
                .duration(750)
                .call(zoom.transform, d3.zoomIdentity);
            clearHighlight();
        }}
    </script>
</body>
</html>"""

        # Write HTML file
        output_path = Path(output_file)
        output_path.write_text(html_content)

        print(f"✅ Interactive HTML visualization created: {output_path.absolute()}")

        # Try to open in browser
        try:
            subprocess.run(["open", str(output_path)], check=False)
            print("📂 Opened in browser")
        except Exception:
            print(
                f"💡 Open {output_path} in your browser to view the interactive graph"
            )

        return str(output_path.absolute())


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Analyze Swift package dependencies"
    )
    parser.add_argument(
        "--output",
        default="package_tree.html",
        help="Output file name (default: package_tree.html)",
    )

    args = parser.parse_args()

    print(args)

    analyzer = PackageAnalyzer()
    analyzer.build_dependency_graph()
    analyzer.render_html_interactive(
        output_file=args.output
        if args.output.endswith(".html")
        else f"{args.output}.html"
    )


if __name__ == "__main__":
    main()
