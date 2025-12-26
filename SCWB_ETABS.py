# -*- coding: utf-8 -*-
import sys
import clr
import os
import re
import csv
import collections
import time

# --- Configuration ---
CONFIG = {
    "ETABS_DLL_PATH": r'C:\Program Files\Computers and Structures\ETABS 21\ETABSv1.dll',
    "TARGET_STORIES": ["5F", "4F", "3F", "2F"],  # Set to ["ALL"] for all stories
    "BASE_OUTPUT_FILENAME": "ETABS_SCWB_Report_v2.txt",
    "TOLERANCE": 1e-5,
    "SCWB_THRESHOLD": 1.25,
    "MATERIAL_FY_MAP": {"SN490": 3.3, "SM570": 4.28},
    "CONCRETE_FC_MAP": {"6": 420, "5": 350, "4": 280},
    "SRC_STEEL_CODE_MAP": {"A": "SM570", "B": "SN490"},
    "STEEL_MODULUS_ES": 2040.0,  # tf/cm^2
    "TARGET_LOAD_PREFIXES": ("RCDY", "RCST"),
    "EXCLUDED_COMBOS": {"RCDY01", "RCDY02"}
}

class SectionParser:
    """Handles parsing of beam and column section properties."""
    
    def __init__(self):
        self._cache = {}

    def get_beam_props(self, section_name):
        if section_name in self._cache:
            return self._cache[section_name]

        props = {"Mp": 0}
        try:
            # Matches BH or RH followed by dimensions and material (e.g., BH500X200X10X16SM570)
            match = re.match(r'(BH|RH)(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
            if match:
                H, B, t_web, t_flange = (float(g) / 10 for g in match.groups()[1:5])
                material = match.group(6).upper()
                Fy = CONFIG["MATERIAL_FY_MAP"].get(material, 0)
                if Fy == 0:
                    raise ValueError(f"Unknown beam material: {material}")

                # Strong axis plastic modulus
                Zp = ((B * t_flange) * (H / 2 - t_flange / 2) + (H - 2 * t_flange) / 2 * t_web * (H - 2 * t_flange) / 4) * 2
                props["Mp"] = Zp * Fy / 100  # tf-m
        except Exception as e:
            # print(f"Warning: Failed to parse beam section '{section_name}': {e}")
            pass

        self._cache[section_name] = props
        return props

    def get_column_props(self, section_name):
        if section_name in self._cache:
            return self._cache[section_name]

        props = {}
        try:
            # Matches BOX dimensions and material/concrete codes (e.g., BOX500x500A5)
            match = re.match(r'BOX(\d+\.?\d*)x(\d+\.?\d*)([A-Z])(\d)', section_name, re.IGNORECASE)
            if match:
                B = H = float(match.group(1)) / 10
                t = float(match.group(2)) / 10
                steel_code, fc_code = match.group(3).upper(), match.group(4)

                steel_type = CONFIG["SRC_STEEL_CODE_MAP"].get(steel_code)
                if not steel_type: raise ValueError(f"Unknown steel code: {steel_code}")

                Fy = CONFIG["MATERIAL_FY_MAP"].get(steel_type, 0)
                if Fy == 0: raise ValueError(f"Unknown steel strength for: {steel_type}")

                fc = CONFIG["CONCRETE_FC_MAP"].get(fc_code, 0)
                if fc == 0: raise ValueError(f"Unknown concrete code: {fc_code}")

                # Geometry properties
                b_inner = B - 2 * t
                Zp = (B**3 - b_inner**3) / 4  # Assuming square box
                As = B**2 - b_inner**2
                Ac = b_inner**2
                Ec = 12000 * (fc)**0.5 / 1000  # tf/cm^2

                props = {"Zp": Zp, "Fy": Fy, "As": As, "Ac": Ac, "Ec": Ec}
        except Exception as e:
            # print(f"Warning: Failed to parse column section '{section_name}': {e}")
            pass

        self._cache[section_name] = props
        return props

class ETABS_SCWB_Analyzer:
    def __init__(self):
        self.SapModel = None
        self.parser = SectionParser()
        self.points_db = {}  # {name: {'x': x, 'y': y, 'z': z}}
        self.frames_db = {}  # {name: {'points': (p1, p2), 'section': name, 'type': 'beam'/'column'}}
        self.connectivity = collections.defaultdict(list) # {point_name: [frame_name, ...]}
        self.story_elevations = {}

    def connect(self):
        try:
            clr.AddReference(CONFIG["ETABS_DLL_PATH"])
            from ETABSv1 import Helper, cHelper, cOAPI, cSapModel
        except Exception as e:
            print(f"Error loading ETABS API: {e}")
            sys.exit(-1)

        try:
            helper = cHelper(Helper())
            myETABSObject = cOAPI(helper.GetObject("CSI.ETABS.API.ETABSObject"))
            self.SapModel = cSapModel(myETABSObject.SapModel)
            print("Successfully connected to ETABS.")
        except Exception as e:
            print(f"Error attaching to ETABS instance: {e}")
            sys.exit(-1)

        # Basic checks
        if not self.SapModel.GetModelIsLocked():
            print("Error: Model is unlocked or analysis not run.")
            sys.exit(-1)

        # Check design results
        DesignSteel = self.SapModel.DesignSteel
        if not DesignSteel.GetResultsAvailable():
            print("Error: Steel design results not available.")
            sys.exit(-1)

    def prefetch_data(self):
        print("\nPre-fetching model data...")
        from ETABSv1 import eUnits
        self.SapModel.SetPresentUnits(eUnits.Ton_cm_C)

        # 1. Fetch Stories
        ret, number_stories, story_names = self.SapModel.Story.GetNameList(0, [])
        for name in story_names:
            ret, elev = self.SapModel.Story.GetElevation(name, 0.0)
            if ret == 0:
                self.story_elevations[name] = elev

        # Determine stories to process
        self.stories_to_process = CONFIG["TARGET_STORIES"]
        if self.stories_to_process == ["ALL"]:
            self.stories_to_process = list(story_names)

        print(f"Stories to process: {self.stories_to_process}")

        # 2. Fetch Points (Bulk)
        # Returns: NumberPoints, PointNames, PointX, PointY, PointZ
        ret, num_points, point_names, px, py, pz = self.SapModel.PointObj.GetAllPoints(0, [], [], [], [])
        if ret == 0:
            for i in range(num_points):
                self.points_db[point_names[i]] = {'x': px[i], 'y': py[i], 'z': pz[i]}
        print(f"Cached {len(self.points_db)} points.")

        # 3. Fetch Frames (Iterative but cached)
        # We iterate once to build connectivity and cache properties
        ret, num_frames, frame_names = self.SapModel.FrameObj.GetNameList(0, [])
        print(f"Processing {num_frames} frames to build connectivity graph...")

        FrameObj = self.SapModel.FrameObj

        # Performance optimization: Reduce COM calls in loop
        # Unfortunately GetPoints and GetSection are per-frame.
        # But we do this ONLY ONCE now, instead of per-joint-per-story.

        count = 0
        for frame_name in frame_names:
            if "BRB" in frame_name: continue

            # Get Points
            ret, p1, p2 = FrameObj.GetPoints(frame_name, "", "")
            if ret != 0: continue

            # Get Section
            ret, section_name, _ = FrameObj.GetSection(frame_name, "", "")

            # Store
            self.frames_db[frame_name] = {
                "points": (p1, p2),
                "section": section_name
            }

            # Update connectivity
            self.connectivity[p1].append(frame_name)
            self.connectivity[p2].append(frame_name)

            count += 1
            if count % 1000 == 0:
                print(f"  Processed {count} frames...")
                
        print(f"Connectivity graph built. {len(self.frames_db)} valid frames indexed.")

        # 4. Setup Load Combos
        self._setup_combos()

    def _setup_combos(self):
        Setup = self.SapModel.Results.Setup
        ret, num_combos, all_combo_names = self.SapModel.RespCombo.GetNameList(0, [])

        target_prefixes = CONFIG["TARGET_LOAD_PREFIXES"]
        excluded = CONFIG["EXCLUDED_COMBOS"]

        self.combo_names = [
            name for name in all_combo_names
            if name.startswith(target_prefixes) and name not in excluded
        ]

        if self.combo_names:
            print(f"Selected {len(self.combo_names)} load combinations for analysis.")
            Setup.DeselectAllCasesAndCombosForOutput()
            for combo in self.combo_names:
                Setup.SetComboSelectedForOutput(combo)
        else:
            print("Warning: No matching load combinations found.")

    def run_analysis(self):
        summary_failures = []
        csv_rows = []

        # Prepare CSV Header
        csv_header = [
            "樓層", "點位",
            "X向梁(1)", "X向梁(1)_Mp", "X向梁(2)", "X向梁(2)_Mp",
            "Y向梁(1)", "Y向梁(1)_Mp", "Y向梁(2)", "Y向梁(2)_Mp",
            "下層柱", "下層柱_Zp", "下層柱_Fy", "下層柱_As", "下層柱_Pu", "下層柱_Pu_adj", "下層柱_Mc",
            "上層柱", "上層柱_Zp", "上層柱_Fy", "上層柱_As", "上層柱_Pu", "上層柱_Pu_adj", "上層柱_Mc",
            "ΣMc", "ΣMb_X", "ΣMb_Y", "強柱弱梁比(X向)", "強柱弱梁比(Y向)"
        ]
        csv_rows.append(csv_header)

        for story_name in self.stories_to_process:
            print(f"\n{'='*20} Processing Story: {story_name} {'='*20}")

            elev = self.story_elevations.get(story_name)
            if elev is None:
                print(f"Story {story_name} not found.")
                continue

            # Identify target points on this story that are part of columns
            target_points = []
            for point_name, coords in self.points_db.items():
                if abs(coords['z'] - elev) < CONFIG["TOLERANCE"]:
                    # Check if this point is connected to a vertical column
                    connected_frames = self.connectivity.get(point_name, [])
                    is_column_node = False
                    for frame_name in connected_frames:
                        f_data = self.frames_db.get(frame_name)
                        if not f_data: continue

                        p1, p2 = f_data['points']
                        z1 = self.points_db[p1]['z']
                        z2 = self.points_db[p2]['z']

                        if abs(z1 - z2) > CONFIG["TOLERANCE"]: # It's a column
                            is_column_node = True
                            break
                    
                    if is_column_node:
                        target_points.append(point_name)

            print(f"Found {len(target_points)} column joints on {story_name}.")
            if not target_points: continue

            story_report_data = {}

            for point_name in target_points:
                result = self._analyze_joint(point_name, elev, story_name)
                if result:
                    story_report_data[point_name] = result
                    csv_rows.append(result["csv_row"])
                    
                    # Check for failures
                    if isinstance(result["scwb_x"], float) and result["scwb_x"] < CONFIG["SCWB_THRESHOLD"]:
                        summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "X", "Ratio": result["scwb_x"]})
                    if isinstance(result["scwb_y"], float) and result["scwb_y"] < CONFIG["SCWB_THRESHOLD"]:
                        summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "Y", "Ratio": result["scwb_y"]})

            self._write_story_report(story_name, story_report_data)

        self._write_csv_report(csv_rows)
        self._write_summary_report(summary_failures)
        if summary_failures:
            self._select_failures_in_etabs(summary_failures)

    def _analyze_joint(self, point_name, story_elev, story_name):
        connected_frames = self.connectivity.get(point_name, [])

        x_beams, y_beams, columns = [], [], []

        p_coords = self.points_db[point_name]
        px, py, pz = p_coords['x'], p_coords['y'], p_coords['z']

        for frame_name in connected_frames:
            f_data = self.frames_db[frame_name]
            p1_name, p2_name = f_data['points']

            # Determine other end coordinates
            other_name = p1_name if p2_name == point_name else p2_name
            o_coords = self.points_db[other_name]
            ox, oy, oz = o_coords['x'], o_coords['y'], o_coords['z']

            frame_info = {"Name": frame_name, "Section": f_data['section']}

            if abs(oz - pz) > CONFIG["TOLERANCE"]:
                # Column
                # Determine Upper/Lower
                # If other point is higher, it's upper column (assuming current point is at story level)
                # But wait, logic in original code:
                # abs(z1-story_elevation)<tolerance and z2>z1 -> p1 is at story, p2 is above. Frame is Upper.
                # Here pz is at story_elev.
                if oz > pz:
                    direction = "上層 (Upper)"
                else:
                    direction = "下層 (Lower)"

                frame_info["Direction"] = direction
                columns.append(frame_info)
                
            elif abs(oy - py) < CONFIG["TOLERANCE"] and abs(ox - px) > CONFIG["TOLERANCE"]:
                # X Beam (Y difference is small, X difference is large)
                x_beams.append(frame_info)
            elif abs(ox - px) < CONFIG["TOLERANCE"] and abs(oy - py) > CONFIG["TOLERANCE"]:
                # Y Beam
                y_beams.append(frame_info)

        # Calculate SCWB
        sum_mc = 0.0

        # We need to call Results.FrameForce for columns. This is still a COM call per column.
        # It's hard to batch this because it depends on specific combos and elements.
        from ETABSv1 import eItemTypeElm

        for col in columns:
            props = self.parser.get_column_props(col["Section"])
            if not props:
                col.update({"Pu_max": 0, "Pu_adj": 0, "Mc": 0})
                continue

            Pu_max = 0.0
            if self.combo_names:
                # FrameForce(Name, ItemTypeElm, NumberResults, ...)
                # Note: Python COM handling of ByRef arrays is tricky.
                # Input arrays can be empty lists.
                ret, n_res, _, _, _, _, _, _, _, P, _, _, _, _, _ = self.SapModel.Results.FrameForce(
                    col["Name"], eItemTypeElm.Elem, 0, [], [], [], [], [], [], [], [], [], [], [], [], []
                )
                if n_res > 0:
                    Pu_max = abs(min(P)) # Compression is negative usually

            denominator = (CONFIG["STEEL_MODULUS_ES"] * props["As"] + props["Ec"] * props["Ac"])
            Pu_adj = 0.0
            Mc = 0.0

            if denominator > 0:
                Pu_adj = Pu_max * (CONFIG["STEEL_MODULUS_ES"] * props["As"] / denominator)
                if props["As"] > 0:
                    axial_stress = Pu_adj / props["As"]
                    if axial_stress < props["Fy"]:
                        Mc = props["Zp"] * (props["Fy"] - axial_stress) / 100 # tf-m

            col.update({"Pu_max": Pu_max, "Pu_adj": Pu_adj, "Mc": Mc})
            sum_mc += Mc

        sum_mb_x = sum(self.parser.get_beam_props(b["Section"]).get("Mp", 0) for b in x_beams)
        sum_mb_y = sum(self.parser.get_beam_props(b["Section"]).get("Mp", 0) for b in y_beams)

        scwb_x = sum_mc / sum_mb_x if sum_mb_x > 0 else "N/A"
        scwb_y = sum_mc / sum_mb_y if sum_mb_y > 0 else "N/A"

        # Build CSV Row
        row = [story_name, point_name]

        # Beams (First 2 of each)
        for beams in [x_beams, y_beams]:
            for i in range(2):
                if i < len(beams):
                    b = beams[i]
                    mp = self.parser.get_beam_props(b["Section"]).get("Mp", 0)
                    row.extend([b["Section"], f"{mp:.2f}"])
                else:
                    row.extend(["", ""])

        # Columns (Lower, then Upper)
        lower = next((c for c in columns if "Lower" in c["Direction"]), None)
        upper = next((c for c in columns if "Upper" in c["Direction"]), None)

        for col in [lower, upper]:
            if col:
                p = self.parser.get_column_props(col["Section"])
                row.extend([
                    col["Section"], f"{p.get('Zp',0):.2f}", f"{p.get('Fy',0):.2f}", f"{p.get('As',0):.2f}",
                    f"{col['Pu_max']:.2f}", f"{col['Pu_adj']:.2f}", f"{col['Mc']:.2f}"
                ])
            else:
                row.extend([''] * 7)

        row.extend([f"{sum_mc:.2f}", f"{sum_mb_x:.2f}", f"{sum_mb_y:.2f}"])
        row.extend([f"{scwb_x:.2f}" if isinstance(scwb_x, float) else scwb_x])
        row.extend([f"{scwb_y:.2f}" if isinstance(scwb_y, float) else scwb_y])

        return {
            "X_Beams": x_beams, "Y_Beams": y_beams, "Columns": columns,
            "SCWB_X": scwb_x, "SCWB_Y": scwb_y,
            "csv_row": row
        }

    def _write_story_report(self, story_name, data):
        filename = f"{os.path.splitext(CONFIG['BASE_OUTPUT_FILENAME'])[0]}_{story_name}.txt"
        filepath = os.path.join(os.getcwd(), filename)

        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(f"ETABS 柱節點連接暨強柱弱梁比報告 (鋼結構)\n{'='*50}\n")
            f.write(f"查詢樓層: {story_name}\n單位: tonf, cm, m\n{'='*50}\n\n")

            for point, res in sorted(data.items()):
                f.write(f"--- 點位 (Joint Unique Name): {point} ---\n")

                f.write("  1. X向梁 (X-Direction Beams):\n")
                if res["X_Beams"]:
                    for b in res["X_Beams"]: f.write(f"     - Unique Name: {b['Name']}, Section: {b['Section']}\n")
                else: f.write("     - (無)\n")
                
                f.write("\n  2. Y向梁 (Y-Direction Beams):\n")
                if res["Y_Beams"]:
                    for b in res["Y_Beams"]: f.write(f"     - Unique Name: {b['Name']}, Section: {b['Section']}\n")
                else: f.write("     - (無)\n")
                
                f.write("\n  3. 柱 (Columns):\n")
                if res["Columns"]:
                    for c in res["Columns"]:
                        f.write(f"     - Unique Name: {c['Name']} ({c['Direction']}), Section: {c['Section']}\n")
                        f.write(f"       - 最大設計壓力 (Pu): {c['Pu_max']:.2f} tonf\n")
                else: f.write("     - (無)\n")

                f.write("\n  4. 強柱弱梁比 (Strong-Column Weak-Beam Ratio):\n")
                sx = res['SCWB_X']
                sy = res['SCWB_Y']
                f.write(f"     - X向 ΣMc/ΣMb: {sx:.2f}\n" if isinstance(sx, float) else f"     - X向 ΣMc/ΣMb: {sx}\n")
                f.write(f"     - Y向 ΣMc/ΣMb: {sy:.2f}\n" if isinstance(sy, float) else f"     - Y向 ΣMc/ΣMb: {sy}\n")
                f.write("\n" + "-"*50 + "\n\n")

        print(f"Report for {story_name} saved to {filepath}")

    def _write_csv_report(self, rows):
        filename = f"{CONFIG['BASE_OUTPUT_FILENAME']}.csv"
        filepath = os.path.join(os.getcwd(), filename)
        with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerows(rows)
        print(f"\nSummary CSV saved to {filepath}")

    def _write_summary_report(self, failures):
        if not failures:
            print(f"\n{'='*20} All points passed SCWB >= {CONFIG['SCWB_THRESHOLD']} {'='*20}")
            return

        filename = f"{os.path.splitext(CONFIG['BASE_OUTPUT_FILENAME'])[0]}_SUMMARY.txt"
        filepath = os.path.join(os.getcwd(), filename)

        print(f"\n{'='*20} Found {len(failures)} points with SCWB < {CONFIG['SCWB_THRESHOLD']}. {'='*20}")
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(f"強柱弱梁比 (SCWB) < {CONFIG['SCWB_THRESHOLD']} 總結報告\n{'='*50}\n\n")

            # Sort by Story index then Point name
            try:
                stories = self.stories_to_process
                failures.sort(key=lambda x: (stories.index(x['Story']) if x['Story'] in stories else 999, x['Point']))
            except:
                failures.sort(key=lambda x: (x['Story'], x['Point']))

            last_story = None
            for fail in failures:
                if fail['Story'] != last_story:
                    f.write(f"\n--- 樓層: {fail['Story']} ---\n")
                    last_story = fail['Story']
                f.write(f"  - 點位: {fail['Point']:<10} | 方向: {fail['Direction']:<2} | SCWB Ratio: {fail['Ratio']:.2f}\n")

        print(f"Failure summary saved to {filepath}")

    def _select_failures_in_etabs(self, failures):
        print(f"\n{'='*20} Selecting failed points in ETABS... {'='*20}")
        unique_points = sorted(list(set(f['Point'] for f in failures)))
        try:
            self.SapModel.SelectObj.ClearSelection()
            for p in unique_points:
                self.SapModel.PointObj.SetSelected(p, True)
            self.SapModel.View.RefreshView()
            print(f"Selected {len(unique_points)} points.")
        except Exception as e:
            print(f"Error selecting points: {e}")

if __name__ == "__main__":
    analyzer = ETABS_SCWB_Analyzer()
    analyzer.connect()
    analyzer.prefetch_data()
    analyzer.run_analysis()
