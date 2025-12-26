# -*- coding: utf-8 -*-
import sys
import clr
import os
import re
import csv # 新增點 1: 匯入 CSV 模組

# --- 使用者設定 ---
target_stories = ["2F","3F","4F","5F"] 
base_output_filename = "ETABS_SCWB_Report_v2" # 基礎名稱將用於 TXT, CSV 和 SUMMARY
tolerance = 1e-5
SCWB_THRESHOLD = 1.25

# --- 斷面屬性與材料強度設定 ---
MATERIAL_FY_MAP = {"SN490": 3.3, "SM570": 4.28}
CONCRETE_FC_MAP = {"6": 420, "5": 350, "4": 280}
SRC_STEEL_CODE_MAP = {"A": "SM570", "B": "SN490"}
STEEL_MODULUS_ES = 2040.0 # tf/cm^2

# --- Section Parsing and Calculation Functions (原封不動) ---
section_properties_cache = {}

def parse_beam_section(section_name):
    if section_name in section_properties_cache: return section_properties_cache[section_name]
    match = re.match(r'BH(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
    if not match: section_properties_cache[section_name] = {"Mp": 0}; return section_properties_cache[section_name]
    try:
        H, B, t_web, t_flange = (float(g) / 10 for g in match.groups()[:4])
        Fy = MATERIAL_FY_MAP.get(match.group(5).upper(), 0)
        if Fy == 0: raise ValueError(f"未知的梁鋼材: {match.group(5).upper()}")
        Zp = ((B * t_flange) * (H / 2 - t_flange / 2) + (H - 2 * t_flange) / 2 * t_web * (H - 2 * t_flange) / 4) * 2
        Mp = Zp * Fy / 100
        section_properties_cache[section_name] = {"Mp": Mp}
        return section_properties_cache[section_name]
    except (ValueError, IndexError) as e:
        print(f"警告：解析梁斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {"Mp": 0}; return section_properties_cache[section_name]

def parse_column_section(section_name):
    if section_name in section_properties_cache: return section_properties_cache[section_name]
    match = re.match(r'BOX(\d+\.?\d*)x(\d+\.?\d*)([A-Z])(\d)', section_name, re.IGNORECASE)
    if not match: section_properties_cache[section_name] = {}; return section_properties_cache[section_name]
    try:
        B = float(match.group(1)) / 10; t = float(match.group(2)) / 10
        steel_type = SRC_STEEL_CODE_MAP.get(match.group(3).upper())
        if not steel_type: raise ValueError(f"未知的柱鋼材代碼: {match.group(3).upper()}")
        Fy = MATERIAL_FY_MAP.get(steel_type, 0)
        if Fy == 0: raise ValueError(f"未知的柱鋼材強度: {steel_type}")
        fc = CONCRETE_FC_MAP.get(match.group(4), 0)
        if fc == 0: raise ValueError(f"未知的混凝土強度代碼: {match.group(4)}")
        Zp = (B**3 - (B - 2*t)**3) / 4
        As = B**2 - (B - 2*t)**2; Ac = (B - 2*t)**2
        Ec = 12000 * (fc)**0.5 / 1000
        props = {"Zp": Zp, "Fy": Fy, "As": As, "Ac": Ac, "Ec": Ec}
        section_properties_cache[section_name] = props
        return props
    except (ValueError, IndexError) as e:
        print(f"警告：解析柱斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {}; return section_properties_cache[section_name]

# --- 連接到 ETABS (原封不動) ---
try:
    clr.AddReference(r'C:\Program Files\Computers and Structures\ETABS 21\ETABSv1.dll')
    from ETABSv1 import *
except Exception as e: print(f"載入 ETABS API 時發生錯誤: {e}"); sys.exit(-1)
try:
    helper = cHelper(Helper())
    myETABSObject = cOAPI(helper.GetObject("CSI.ETABS.API.ETABSObject"))
    SapModel = cSapModel(myETABSObject.SapModel)
    print("成功連接到 ETABS 實例。")
except Exception as e: print(f"找不到正在運行的 ETABS 實例，或附加時發生錯誤: {e}"); sys.exit(-1)

# --- 主要處理流程 (原封不動) ---
try:
    if not SapModel.GetModelIsLocked(): print("錯誤：模型尚未執行分析或已被解鎖。"); sys.exit(-1)
    DesignSteel = cDesignSteel(SapModel.DesignSteel)
    if not DesignSteel.GetResultsAvailable(): print("錯誤：鋼結構設計尚未執行。"); sys.exit(-1)
    print("模型已分析並完成鋼結構設計，開始讀取資料...")
    
    print("\n開始預先處理全局模型數據...")
    SapModel.SetPresentUnits(eUnits.Ton_cm_C)

    # *** 最終風格修正點：將物件實例化分開寫在獨立行 ***
    FrameObj = cFrameObj(SapModel.FrameObj)
    PointObj = cPointObj(SapModel.PointObj)
    Results = cAnalysisResults(SapModel.Results)
    Setup = cAnalysisResultsSetup(Results.Setup)

    stories_to_process = target_stories if target_stories != ["ALL"] else SapModel.Story.GetNameList(0, [])[2]
    print(f"已指定分析 {len(stories_to_process)} 個樓層: {stories_to_process}")

    _, _, AllComboNames = SapModel.RespCombo.GetNameList(0, [])
    target_prefixes, excluded_combos = ("RCDY", "RCST"), {"RCDY01", "RCDY02"}
    ComboName = [name for name in AllComboNames if name.startswith(target_prefixes) and name not in excluded_combos]
    if ComboName:
        print(f"成功篩選出 {len(ComboName)} 個指定的設計荷載組合進行分析。")
        Setup.DeselectAllCasesAndCombosForOutput()
        for combo in ComboName: Setup.SetComboSelectedForOutput(combo)
    else: print("警告：找不到任何符合條件的荷載組合。")

    _, _, AllPointNames, _, _, AllPointZ = PointObj.GetAllPoints(0, [], [], [], [])
    point_z_map = {name: z for name, z in zip(AllPointNames, AllPointZ)}
    _, _, AllFrameNames = FrameObj.GetNameList(0, [])
    all_column_endpoints = set()
    for frame_name in AllFrameNames:
        if "BRB" in frame_name: continue
        p1, p2 = "", ""; FrameObj.GetPoints(frame_name, p1, p2)
        z1, z2 = point_z_map.get(p1), point_z_map.get(p2)
        if z1 is not None and z2 is not None and abs(z1 - z2) > tolerance:
            all_column_endpoints.add(p1); all_column_endpoints.add(p2)
    print(f"全局數據處理完成！共識別出 {len(all_column_endpoints)} 個柱端點。")

    summary_failures = []
    
    # *** 新增點 2: 在所有迴圈外準備 CSV 檔案 ***
    csv_filename = f"{base_output_filename}.csv"
    csv_output_path = os.path.join(os.getcwd(), csv_filename)
    csv_header = ["樓層", "點位", "X向梁(1)", "X向梁(2)", "Y向梁(1)", "Y向梁(2)", "下層柱", "下層柱Pu", "上層柱", "上層柱Pu", "強柱弱梁比(X向)", "強柱弱梁比(Y向)"]

    with open(csv_output_path, 'w', newline='', encoding='utf-8-sig') as csvfile:
        csv_writer = csv.writer(csvfile)
        csv_writer.writerow(csv_header) # 寫入標頭

        # --- 主迴圈：遍歷所有指定的樓層 (原封不動) ---
        for story_name in stories_to_process:
            print(f"\n{'='*20} 開始處理樓層: {story_name} {'='*20}")
            report_data = {}
            story_elevation = SapModel.Story.GetElevation(story_name, 0.0)[1]
            print(f"目標樓層 '{story_name}' 標高: {story_elevation:.2f} cm")

            target_points = [p for p in all_column_endpoints if p in point_z_map and abs(point_z_map[p] - story_elevation) < tolerance]
            if not target_points: print(f"在 '{story_name}' 找不到連接到柱的點位，已跳過。"); continue
            print(f"篩選完成！在 '{story_name}' 找到 {len(target_points)} 個柱節點，開始分析...")

            for point_name in sorted(target_points):
                point_data = {"X_Beams": [], "Y_Beams": [], "Columns": [], "SCWB_X": "N/A", "SCWB_Y": "N/A"}
                _, _, obj_types, obj_names, _ = PointObj.GetConnectivity(point_name, 0, [], [], [])
                for obj_type, frame_name in zip(obj_types, obj_names):
                    if obj_type == 2:
                        section_name = FrameObj.GetSection(frame_name, "", "")[1]
                        p1, p2 = "", ""; FrameObj.GetPoints(frame_name, p1, p2)
                        x1,y1,z1 = PointObj.GetCoordCartesian(p1,0,0,0,"Global")[1:4]
                        x2,y2,z2 = PointObj.GetCoordCartesian(p2,0,0,0,"Global")[1:4]
                        frame_info = {"Name": frame_name, "Section": section_name}
                        if abs(z1-z2) > tolerance and "BRB" not in frame_name:
                            frame_info["Direction"] = "上層 (Upper)" if (abs(z1-story_elevation)<tolerance and z2>z1 or abs(z2-story_elevation)<tolerance and z1>z2) else "下層 (Lower)"
                            point_data["Columns"].append(frame_info)
                        elif abs(y1-y2)<tolerance and abs(x1-x2)>tolerance: point_data["X_Beams"].append(frame_info)
                        elif abs(x1-x2)<tolerance and abs(y1-y2)>tolerance: point_data["Y_Beams"].append(frame_info)
                
                sum_mc = 0.0
                for col in point_data["Columns"]:
                    Pu_max_design = 0.0
                    if ComboName:
                        _, NumResults, P = Results.FrameForce(col["Name"], eItemTypeElm(0), 0, [], [], [], [], [], [], [], [], [], [], [], [], [])[9:11]
                        if NumResults > 0: Pu_max_design = abs(min(P))
                    col["Pu_max_design"] = Pu_max_design
                    props = parse_column_section(col["Section"])
                    if not props: continue
                    denominator = (STEEL_MODULUS_ES*props["As"] + props["Ec"]*props["Ac"])
                    if denominator==0 or props["As"]==0: continue
                    Pu_adjusted = Pu_max_design * (STEEL_MODULUS_ES*props["As"]/denominator)
                    axial_stress = Pu_adjusted/props["As"]
                    Mc = 0
                    if axial_stress < props["Fy"]: Mc = props["Zp"]*(props["Fy"]-axial_stress)/100
                    sum_mc += Mc
                
                sum_mb_x = sum(parse_beam_section(b["Section"]).get("Mp", 0) for b in point_data["X_Beams"])
                sum_mb_y = sum(parse_beam_section(b["Section"]).get("Mp", 0) for b in point_data["Y_Beams"])
                scwb_x = sum_mc / sum_mb_x if sum_mb_x > 0 else "N/A"
                scwb_y = sum_mc / sum_mb_y if sum_mb_y > 0 else "N/A"

                point_data["SCWB_X"], point_data["SCWB_Y"] = scwb_x, scwb_y
                if isinstance(scwb_x, float) and scwb_x < SCWB_THRESHOLD: summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "X", "Ratio": scwb_x})
                if isinstance(scwb_y, float) and scwb_y < SCWB_THRESHOLD: summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "Y", "Ratio": scwb_y})

                report_data[point_name] = point_data
                
                # *** 新增點 3: 格式化並寫入 CSV 行 ***
                row = [''] * 12
                row[0], row[1] = story_name, point_name
                if len(point_data["X_Beams"])>0: row[2]=point_data["X_Beams"][0]["Section"]
                if len(point_data["X_Beams"])>1: row[3]=point_data["X_Beams"][1]["Section"]
                if len(point_data["Y_Beams"])>0: row[4]=point_data["Y_Beams"][0]["Section"]
                if len(point_data["Y_Beams"])>1: row[5]=point_data["Y_Beams"][1]["Section"]
                lower_col = next((c for c in point_data["Columns"] if c["Direction"]=="下層 (Lower)"), None)
                upper_col = next((c for c in point_data["Columns"] if c["Direction"]=="上層 (Upper)"), None)
                if lower_col: row[6], row[7] = lower_col["Section"], f"{lower_col.get('Pu_max_design', 0.0):.2f}"
                if upper_col: row[8], row[9] = upper_col["Section"], f"{upper_col.get('Pu_max_design', 0.0):.2f}"
                row[10] = f"{scwb_x:.2f}" if isinstance(scwb_x, float) else scwb_x
                row[11] = f"{scwb_y:.2f}" if isinstance(scwb_y, float) else scwb_y
                csv_writer.writerow(row)

            # --- 輸出檔案 (針對當前樓層) (此區塊邏輯不變) ---
            txt_filename = f"{base_output_filename}_{story_name}.txt"
            txt_output_path = os.path.join(os.getcwd(), txt_filename)
            with open(txt_output_path, 'w', encoding='utf-8') as f:
                f.write(f"ETABS 柱節點連接暨強柱弱梁比報告 (鋼結構)\n"); f.write("="*50+"\n")
                f.write(f"查詢樓層: {story_name}\n"); f.write(f"單位: tonf, cm, m\n"); f.write("="*50+"\n\n")
                for point, data in sorted(report_data.items()):
                    f.write(f"--- 點位 (Joint Unique Name): {point} ---\n")
                    f.write("  1. X向梁 (X-Direction Beams):\n")
                    if data["X_Beams"]: [f.write(f"     - Unique Name: {b['Name']}, Section: {b['Section']}\n") for b in data["X_Beams"]]
                    else: f.write("     - (無)\n")
                    f.write("\n  2. Y向梁 (Y-Direction Beams):\n")
                    if data["Y_Beams"]: [f.write(f"     - Unique Name: {b['Name']}, Section: {b['Section']}\n") for b in data["Y_Beams"]]
                    else: f.write("     - (無)\n")
                    f.write("\n  3. 柱 (Columns):\n")
                    if data["Columns"]:
                        for col in data["Columns"]:
                            pu_val = col.get('Pu_max_design', 'N/A')
                            f.write(f"     - Unique Name: {col['Name']} ({col['Direction']}), Section: {col['Section']}\n")
                            f.write(f"       - 最大設計壓力 (Pu): {pu_val:.2f} tonf\n" if isinstance(pu_val, float) else f"       - 最大設計壓力 (Pu): {pu_val}\n")
                    else: f.write("     - (無)\n")
                    f.write("\n  4. 強柱弱梁比 (Strong-Column Weak-Beam Ratio):\n")
                    scwb_x, scwb_y = data['SCWB_X'], data['SCWB_Y']
                    f.write(f"     - X向 ΣMc/ΣMb: {scwb_x:.2f}\n" if isinstance(scwb_x, float) else f"     - X向 ΣMc/ΣMb: {scwb_x}\n")
                    f.write(f"     - Y向 ΣMc/ΣMb: {scwb_y:.2f}\n" if isinstance(scwb_y, float) else f"     - Y向 ΣMc/ΣMb: {scwb_y}\n")
                    f.write("\n" + "-"*50 + "\n\n")
            print(f"樓層 '{story_name}' 的詳細報告 (.txt) 已成功產生！檔案儲存至: {txt_output_path}")

    print(f"\nCSV 總報告已成功產生！檔案儲存至: {csv_output_path}")

    # --- 輸出總結報告 (此區塊邏輯不變) ---
    if summary_failures:
        summary_filename = f"{base_output_filename}_SUMMARY.txt"
        summary_path = os.path.join(os.getcwd(), summary_filename)
        print(f"\n{'='*20} 發現 SCWB < {SCWB_THRESHOLD} 的點位，正在產生總結報告... {'='*20}")
        with open(summary_path, 'w', encoding='utf-8') as f:
            f.write(f"強柱弱梁比 (SCWB) < {SCWB_THRESHOLD} 總結報告\n")
            f.write("="*50 + "\n\n")
            last_story = None
            for failure in sorted(summary_failures, key=lambda x: (stories_to_process.index(x['Story']), x['Point'])):
                if failure['Story'] != last_story:
                    f.write(f"\n--- 樓層: {failure['Story']} ---\n")
                    last_story = failure['Story']
                f.write(f"  - 點位: {failure['Point']:<10} | 方向: {failure['Direction']:<2} | SCWB Ratio: {failure['Ratio']:.2f}\n")
        print(f"總結報告已成功產生！檔案儲存至: {summary_path}")
    else:
        print(f"\n{'='*20} 檢查完畢，所有點位的 SCWB 均 >= {SCWB_THRESHOLD} {'='*20}")

except Exception as e:
    print(f"\n處理過程中發生未預期的錯誤: {e}")
finally:
    SapModel = None; myETABSObject = None
    print("\n已與 ETABS 斷開連接。")