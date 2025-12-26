# -*- coding: utf-8 -*-
import sys
import clr
import os
import re
import csv

# --- 使用者設定 ---
#target_stories = ["2F","3F"] 
target_stories = [
    "28F", "27F", "26F", "25F", "24F", "23F", "22F", "21F", "20F", 
    "19F", "18F", "17F", "16F", "15F", "14F", "13F", "12F", "11F", 
    "10F", "9F", "8F", "7F", "6F", "5F", "4F", "3F", "2F"
]
base_output_filename = "ETABS_SCWB_Report_v2_CT114002.txt"
tolerance = 1e-5
SCWB_THRESHOLD = 1.25

# --- 斷面屬性與材料強度設定 ---
MATERIAL_FY_MAP = {"SN490": 3.3, "SM570": 4.28}
CONCRETE_FC_MAP = {"70": 700, "56": 560, "42": 420}
SRC_STEEL_CODE_MAP = {"C": "SM570", "B": "SN490"}
STEEL_MODULUS_ES = 2040.0 # tf/cm^2

# --- Section Parsing and Calculation Functions ---
section_properties_cache = {}

def parse_beam_section(section_name):
    if section_name in section_properties_cache: return section_properties_cache[section_name]
    match = re.match(r'(BH|RH)(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
    if not match:
        section_properties_cache[section_name] = {"Mp": 0}
        return section_properties_cache[section_name]
    
    try:
        H, B, t_web, t_flange = (float(g) / 10 for g in match.groups()[1:5])
        material = match.group(6).upper()
        Fy = MATERIAL_FY_MAP.get(material, 0)
        if Fy == 0: raise ValueError(f"未知的梁鋼材: {material}")
        Zp = ((B * t_flange) * (H / 2 - t_flange / 2) + (H - 2 * t_flange) / 2 * t_web * (H - 2 * t_flange) / 4) * 2
        Mp = Zp * Fy / 100 # tf-m
        section_properties_cache[section_name] = {"Mp": Mp}
        return section_properties_cache[section_name]
    except (ValueError, IndexError) as e:
        print(f"警告：解析梁斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {"Mp": 0}; return section_properties_cache[section_name]

def parse_column_section(section_name):
    if section_name in section_properties_cache: return section_properties_cache[section_name]
    match = re.match(r'CF(\d+\.?\d*)x(\d+\.?\d*)x(\d+\.?\d*)([A-Z])(\d+)', section_name, re.IGNORECASE)
    if not match: section_properties_cache[section_name] = {}; return section_properties_cache[section_name]
    try:
        H = float(match.group(1))
        B = float(match.group(2))
        t = float(match.group(3))
        steel_code, fc_code = match.group(4).upper(), match.group(5)
        steel_type = SRC_STEEL_CODE_MAP.get(steel_code)
        if not steel_type: raise ValueError(f"未知的柱鋼材代碼: {steel_code}")
        Fy = MATERIAL_FY_MAP.get(steel_type, 0)
        if Fy == 0: raise ValueError(f"未知的柱鋼材強度: {steel_type}")
        fc = CONCRETE_FC_MAP.get(fc_code, 0)
        if fc == 0: raise ValueError(f"未知的混凝土強度代碼: {fc_code}")
        Zp_y = (B*(H**2) - (B - 2*t) * (H - 2*t)**2) / 4
        Zp_x = (H*(B**2) - (H - 2*t) * (B - 2*t)**2) / 4
        As = B*H - (B - 2*t)*(H - 2*t); Ac = (B - 2*t)*(H - 2*t)
        Ec = 12000 * (fc)**0.5 / 1000 # tf/cm^2
        props = {"Zp_x": Zp_x,"Zp_y": Zp_y, "Fy": Fy, "As": As, "Ac": Ac, "Ec": Ec}
        section_properties_cache[section_name] = props
        return props
    except (ValueError, IndexError) as e:
        print(f"警告：解析柱斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {}; return section_properties_cache[section_name]

# --- 連接到 ETABS ---
try:
    clr.AddReference(r'C:\Program Files\Computers and Structures\ETABS 21\ETABSv1.dll')
    from ETABSv1 import *
except Exception as e:
    print(f"載入 ETABS API 時發生錯誤: {e}"); sys.exit(-1)
try:
    helper = cHelper(Helper())
    myETABSObject = cOAPI(helper.GetObject("CSI.ETABS.API.ETABSObject"))
    SapModel = cSapModel(myETABSObject.SapModel)
    print("成功連接到 ETABS 實例。")
except Exception as e:
    print(f"找不到正在運行的 ETABS 實例，或附加時發生錯誤: {e}"); sys.exit(-1)

# --- 主要處理流程 ---
try:
    if not SapModel.GetModelIsLocked(): print("錯誤：模型尚未執行分析或已被解鎖。"); sys.exit(-1)
    DesignSteel = cDesignSteel(SapModel.DesignSteel)
    if not DesignSteel.GetResultsAvailable(): print("錯誤：鋼結構設計尚未執行。"); sys.exit(-1)
    print("模型已分析並完成鋼結構設計，開始讀取資料...")
    
    # --- 全局數據預處理 (僅執行一次) ---
    print("\n開始預先處理全局模型數據...")
    SapModel.SetPresentUnits(eUnits.Ton_cm_C)
    
    FrameObj = cFrameObj(SapModel.FrameObj)
    PointObj = cPointObj(SapModel.PointObj)
    Results = cAnalysisResults(SapModel.Results)
    Setup = cAnalysisResultsSetup(Results.Setup)

    stories_to_process = target_stories if target_stories != ["ALL"] else SapModel.Story.GetNameList(0, [])[2]
    print(f"已指定分析 {len(stories_to_process)} 個樓層: {stories_to_process}")

    NumberCombos, AllComboNames = 0, []
    [ret, NumberCombos, AllComboNames] = SapModel.RespCombo.GetNameList(NumberCombos, AllComboNames)
    target_prefixes, excluded_combos = ("USDDYN", "USDW"), {"USDDYN01", "USDDYN02"}
    ComboName = [name for name in AllComboNames if name.startswith(target_prefixes) and name not in excluded_combos]
    if ComboName:
        print(f"成功篩選出 {len(ComboName)} 個指定的設計荷載組合進行分析。")
        Setup.DeselectAllCasesAndCombosForOutput()
        for combo in ComboName: Setup.SetComboSelectedForOutput(combo)
    else: print("警告：找不到任何符合條件的荷載組合。")

    NumberPoints, AllPointNames, _, _, AllPointZ = 0, [], [], [], []
    [ret, NumberPoints, AllPointNames, _, _, AllPointZ] = PointObj.GetAllPoints(NumberPoints, AllPointNames, [], [], AllPointZ)
    point_z_map = {name: z for name, z in zip(AllPointNames, AllPointZ)}
    
    NumberFrames, AllFrameNames = 0, []
    [ret, NumberFrames, AllFrameNames] = FrameObj.GetNameList(NumberFrames, AllFrameNames)
    all_column_endpoints = set()
    for frame_name in AllFrameNames:
        if "BRB" in frame_name: continue
        PointName1, PointName2 = "", ""
        [ret, PointName1, PointName2] = FrameObj.GetPoints(frame_name, PointName1, PointName2)
        z1, z2 = point_z_map.get(PointName1), point_z_map.get(PointName2)
        if z1 is not None and z2 is not None and abs(z1 - z2) > tolerance:
            all_column_endpoints.add(PointName1); all_column_endpoints.add(PointName2)
    print(f"全局數據處理完成！共識別出 {len(all_column_endpoints)} 個柱端點。")

    summary_failures = []

    # 在所有迴圈外準備 CSV 檔案
    csv_filename = f"{base_output_filename}.csv"
    csv_output_path = os.path.join(os.getcwd(), csv_filename)
    csv_header = [
        "樓層", "點位", 
        "X向梁(1)", "X向梁(1)_Mp", "X向梁(2)", "X向梁(2)_Mp", 
        "Y向梁(1)", "Y向梁(1)_Mp", "Y向梁(2)", "Y向梁(2)_Mp",
        "下層柱", "下層柱_Zp_x", "下層柱_Zp_y", "下層柱_Fy", "下層柱_As", "下層柱_Pu", "下層柱_Pu_adj", "下層柱_Mc_x", "下層柱_Mc_y"
        "上層柱", "上層柱_Zp_x", "上層柱_Zp_y", "上層柱_Fy", "上層柱_As", "上層柱_Pu", "上層柱_Pu_adj", "上層柱_Mc_x", "上層柱_Mc_y"
        "ΣMc_X", "ΣMc_Y", "ΣMb_X", "ΣMb_Y", "強柱弱梁比(X向)", "強柱弱梁比(Y向)"
    ]

    with open(csv_output_path, 'w', newline='', encoding='utf-8-sig') as csvfile:
        csv_writer = csv.writer(csvfile)
        csv_writer.writerow(csv_header)

        for story_name in stories_to_process:
            print(f"\n{'='*20} 開始處理樓層: {story_name} {'='*20}")
            report_data, story_elevation = {}, 0.0
            [ret, story_elevation] = SapModel.Story.GetElevation(story_name, story_elevation)
            if ret != 0: print(f"警告：找不到 '{story_name}'，已跳過。"); continue
            print(f"目標樓層 '{story_name}' 標高: {story_elevation:.2f} cm")

            target_points = [p for p in all_column_endpoints if p in point_z_map and abs(point_z_map[p] - story_elevation) < tolerance]
            if not target_points: print(f"在 '{story_name}' 找不到連接到柱的點位，已跳過。"); continue
            print(f"篩選完成！在 '{story_name}' 找到 {len(target_points)} 個柱節點，開始分析...")
                
            for point_name in target_points:
                report_data[point_name] = {"X_Beams": [], "Y_Beams": [], "Columns": [], "SCWB_X": "N/A", "SCWB_Y": "N/A"}
                NumberItems, ObjectType, ObjectName, _ = 0, [], [], []
                [ret, NumberItems, ObjectType, ObjectName, _] = PointObj.GetConnectivity(point_name, NumberItems, ObjectType, ObjectName, [])

                for i in range(NumberItems):
                    if ObjectType[i] == 2: # Frame
                        frame_name, section_name = ObjectName[i], ""
                        [ret, section_name, _] = FrameObj.GetSection(frame_name, section_name, "")
                        PointName1, PointName2 = "", ""
                        [ret, PointName1, PointName2] = FrameObj.GetPoints(frame_name, PointName1, PointName2)
                        x1, y1, z1, x2, y2, z2, CSys = (0.0,)*6 + ("Global",)
                        [ret, x1, y1, z1] = PointObj.GetCoordCartesian(PointName1, x1, y1, z1, CSys)
                        [ret, x2, y2, z2] = PointObj.GetCoordCartesian(PointName2, x2, y2, z2, CSys)
                    
                        frame_info = {"Name": frame_name, "Section": section_name}
                    
                        if abs(z1-z2) > tolerance and "BRB" not in frame_name:
                            frame_info["Direction"] = "上層 (Upper)" if (abs(z1-story_elevation)<tolerance and z2>z1 or abs(z2-story_elevation)<tolerance and z1>z2) else "下層 (Lower)"
                            report_data[point_name]["Columns"].append(frame_info)
                        elif abs(y1-y2) < tolerance and abs(x1-x2) > tolerance: report_data[point_name]["X_Beams"].append(frame_info)
                        elif abs(x1-x2) < tolerance and abs(y1-y2) > tolerance: report_data[point_name]["Y_Beams"].append(frame_info)

                # --- SCWB 計算 ---
                sum_mc_x = 0.0
                sum_mc_y = 0.0
                for col in report_data[point_name]["Columns"]:
                    props = parse_column_section(col["Section"])
                    if not props: continue

                    Pu_max_design = 0.0
                    if ComboName:
                        NumResults, P = 0, []
                        [ret, NumResults, _, _, _, _, _, _, _, P, _, _, _, _, _] = Results.FrameForce(col["Name"], eItemTypeElm(0), 0, [], [], [], [], [], [], [], P, [], [], [], [], [])
                        if NumResults > 0: Pu_max_design = abs(min(P)) # Pu in tonf
                
                    denominator = (STEEL_MODULUS_ES * props["As"] + props["Ec"] * props["Ac"])
                    if denominator == 0: continue
                    Pu_adjusted = Pu_max_design * (STEEL_MODULUS_ES * props["As"] / denominator)

                    if props["As"] == 0: continue
                    axial_stress = Pu_adjusted / props["As"]
                
                    if axial_stress >= props["Fy"]:
                        Mc_x = 0
                        Mc_y = 0
                    else: 
                        Mc_x = props["Zp_x"] * (props["Fy"] - axial_stress) / 100 # tf-m
                        Mc_y = props["Zp_y"] * (props["Fy"] - axial_stress) / 100 # tf-m

                    col["Pu_max_design"] = Pu_max_design
                    col["Pu_adjusted"] = Pu_adjusted
                    col["Mc_x"] = Mc_x
                    col["Mc_y"] = Mc_y
                    sum_mc_x += Mc_x
                    sum_mc_y += Mc_y

                sum_mb_x = sum(parse_beam_section(beam["Section"]).get("Mp", 0) for beam in report_data[point_name]["X_Beams"])
                sum_mb_y = sum(parse_beam_section(beam["Section"]).get("Mp", 0) for beam in report_data[point_name]["Y_Beams"])

                if sum_mb_x > 0: report_data[point_name]["SCWB_X"] = sum_mc_x / sum_mb_x
                if sum_mb_y > 0: report_data[point_name]["SCWB_Y"] = sum_mc_y / sum_mb_y

                scwb_x = report_data[point_name]["SCWB_X"]
                scwb_y = report_data[point_name]["SCWB_Y"]
                if isinstance(scwb_x, float) and scwb_x < SCWB_THRESHOLD:
                    summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "X", "Ratio": scwb_x})
                if isinstance(scwb_y, float) and scwb_y < SCWB_THRESHOLD:
                    summary_failures.append({"Story": story_name, "Point": point_name, "Direction": "Y", "Ratio": scwb_y})

                point_data = report_data[point_name]

                # *** 修改點 3: 格式化並寫入詳細的 CSV 行 ***
                row = []
                # Joint Info
                row.extend([story_name, point_name])
                # Beams
                x_beams = point_data["X_Beams"]; y_beams = point_data["Y_Beams"]
                row.extend([x_beams[0]["Section"] if len(x_beams)>0 else "", f'{parse_beam_section(x_beams[0]["Section"]).get("Mp",0):.2f}' if len(x_beams)>0 else ""])
                row.extend([x_beams[1]["Section"] if len(x_beams)>1 else "", f'{parse_beam_section(x_beams[1]["Section"]).get("Mp",0):.2f}' if len(x_beams)>1 else ""])
                row.extend([y_beams[0]["Section"] if len(y_beams)>0 else "", f'{parse_beam_section(y_beams[0]["Section"]).get("Mp",0):.2f}' if len(y_beams)>0 else ""])
                row.extend([y_beams[1]["Section"] if len(y_beams)>1 else "", f'{parse_beam_section(y_beams[1]["Section"]).get("Mp",0):.2f}' if len(y_beams)>1 else ""])
                # Columns
                lower_col = next((c for c in point_data["Columns"] if c["Direction"]=="下層 (Lower)"), None)
                upper_col = next((c for c in point_data["Columns"] if c["Direction"]=="上層 (Upper)"), None)
                
                if lower_col:
                    props = parse_column_section(lower_col["Section"])
                    row.extend([
                        lower_col["Section"], f"{props.get('Zp_x', 0):.2f}", f"{props.get('Zp_y', 0):.2f}", f"{props.get('Fy', 0):.2f}", f"{props.get('As', 0):.2f}",
                        f"{lower_col.get('Pu_max_design', 0):.2f}", f"{lower_col.get('Pu_adjusted', 0):.2f}", f"{lower_col.get('Mc_x', 0):.2f}", f"{lower_col.get('Mc_y', 0):.2f}"
                    ])
                else: row.extend([''] * 7)
                
                if upper_col:
                    props = parse_column_section(upper_col["Section"])
                    row.extend([
                        upper_col["Section"], f"{props.get('Zp_x', 0):.2f}", f"{props.get('Zp_y', 0):.2f}", f"{props.get('Fy', 0):.2f}", f"{props.get('As', 0):.2f}",
                        f"{upper_col.get('Pu_max_design', 0):.2f}", f"{upper_col.get('Pu_adjusted', 0):.2f}", f"{upper_col.get('Mc_x', 0):.2f}", f"{upper_col.get('Mc_y', 0):.2f}"
                    ])
                else: row.extend([''] * 7)

                # Summary
                row.extend([f"{sum_mc_x:.2f}", f"{sum_mc_y:.2f}", f"{sum_mb_x:.2f}", f"{sum_mb_y:.2f}"])
                row.extend([f"{scwb_x:.2f}" if isinstance(scwb_x, float) else scwb_x, f"{scwb_y:.2f}" if isinstance(scwb_y, float) else scwb_y])
                csv_writer.writerow(row)

            # --- 輸出檔案 (針對當前樓層) ---
            base, ext = os.path.splitext(base_output_filename)
            dynamic_filename = f"{base}_{story_name}{ext}"
            output_path = os.path.join(os.getcwd(), dynamic_filename)
            with open(output_path, 'w', encoding='utf-8') as f:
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
                            pu_val = col.get('Pu_max_design', 0.0)
                            f.write(f"     - Unique Name: {col['Name']} ({col['Direction']}), Section: {col['Section']}\n")
                            f.write(f"       - 最大設計壓力 (Pu): {pu_val:.2f} tonf\n")
                    else: f.write("     - (無)\n")
                
                    f.write("\n  4. 強柱弱梁比 (Strong-Column Weak-Beam Ratio):\n")
                    scwb_x, scwb_y = data['SCWB_X'], data['SCWB_Y']
                    f.write(f"     - X向 ΣMc/ΣMb: {scwb_x:.2f}\n" if isinstance(scwb_x, float) else f"     - X向 ΣMc/ΣMb: {scwb_x}\n")
                    f.write(f"     - Y向 ΣMc/ΣMb: {scwb_y:.2f}\n" if isinstance(scwb_y, float) else f"     - Y向 ΣMc/ΣMb: {scwb_y}\n")
                    f.write("\n" + "-"*50 + "\n\n")
            print(f"樓層 '{story_name}' 的報告已成功產生！檔案儲存至: {output_path}")

    print(f"\nCSV 總報告已成功產生！檔案儲存至: {csv_output_path}")

    # 在所有樓層處理完畢後，輸出總結報告
    if summary_failures:
        summary_filename = f"{os.path.splitext(base_output_filename)[0]}_SUMMARY.txt"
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
        print(f"\n{'='*20} 正在 ETABS 模型中選取不合格的點位... {'='*20}")
        try:
            unique_failure_points = sorted(list(set(f['Point'] for f in summary_failures)))
            SapModel.SelectObj.ClearSelection()
            error_count = 0
            for point_name in unique_failure_points:
                ret = PointObj.SetSelected(point_name, True) # ItemType=0 (Objects)
                if ret != 0:
                    error_count += 1
                    print(f"警告：選取點位 '{point_name}' 失敗。")
            
            SapModel.View.RefreshView() # 刷新視窗
            if error_count == 0:
                print(f"成功選取 {len(unique_failure_points)} 個不合格點位。請在 ETABS 視窗中檢視。")
            else:
                print(f"完成選取，但其中有 {error_count} 個點位選取失敗。")
        except Exception as e:
            print(f"在選取點位過程中發生錯誤: {e}")

    else:
        print(f"\n{'='*20} 檢查完畢，所有點位的 SCWB 均 >= {SCWB_THRESHOLD} {'='*20}")

except Exception as e:
    print(f"\n處理過程中發生未預期的錯誤: {e}")
finally:
    SapModel = None; myETABSObject = None
    print("\n已與 ETABS 斷開連接。")