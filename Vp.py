import sys
import comtypes.client
import pandas as pd
import numpy as np
import re

# --- 
# ‼️‼️‼️ 使用者設定 ‼️‼️‼️
# ---
# 
# ‼️ 1. 載重組合
USER_LOAD_COMBO = "SPECXF"
#
# ‼️ 2. 選擇要計算的方向: 'X' 或 'Y'
#    'X' = 使用柱的 M3 作為 Mce，且只考慮 X 向的梁
#    'Y' = 使用柱的 M2 作為 Mce，且只考慮 Y 向的梁
DIRECTION_TO_CALCULATE = 'X'
#
# -----------------------------------

# --- 表格名稱 (TableKeys) ---
TABLE_ASSIGN = "Frame Assignments - Summary"
TABLE_COL_CONNECT = "Column Object Connectivity"
TABLE_BEAM_CONNECT = "Beam Object Connectivity"
TABLE_FORCES_COLS = "Element Forces - Columns" # (柱)
TABLE_FORCES_BEAMS = "Element Forces - Beams"  # (梁)
TABLE_JOINTS = "Objects and Elements - Joints" # (座標)
# -----------------------------------

# --- Mp 計算設定 ---
MATERIAL_FY_MAP = {"SN490": 3.3, "SM570": 4.28}
section_properties_cache = {}
# -----------------------------------


# ==============================================================================
# 
# 輔助函式 (來自所有腳本)
# 
# ==============================================================================

def connect_etabs():
    """連接到 CSiETABS.exe 的一個活動實例"""
    try:
        helper = comtypes.client.CreateObject("ETABSv1.Helper")
        helper = helper.QueryInterface(comtypes.gen.ETABSv1.cHelper)
        EtabsObject = helper.GetObject("CSI.ETABS.API.ETABSObject")
        SapModel = EtabsObject.SapModel
        print("✅ 成功連接到 ETABS。")
        
        if not SapModel.GetModelIsLocked():
            print("❌ 錯誤：模型未鎖定 (Unlocked)。")
            print("   請先執行分析並儲存，確保模型處於「鎖定」狀態。")
            sys.exit(-1)
        print("✅ 模型已鎖定，符合要求。")
        return SapModel
    except (OSError, comtypes.COMError):
        print("❌ 錯誤：無法連接到 ETABS。")
        sys.exit(-1)

def set_units(SapModel):
    """設定 ETABS API 單位為 ton-f, m"""
    # 根據您的 API 文件，ton-f, m 的代碼是 12
    ton_m_units = 12
    ret = SapModel.SetPresentUnits(ton_m_units)
    if ret == 0:
        print(f"✅ 單位已設定為: ton-f, m (代碼 12)")
    else:
        print(f"⚠️ 警告：設定單位失敗 (代碼: {ret})。")

def get_table_as_dataframe(SapModel, table_key, group_name=""):
    """
    (V11 最終修正版 - 基於 V9/V10 除錯輸出)
    從 ETABS 讀取一個資料表，並將其轉換為 pandas DataFrame。
    """
    print(f"... 正在讀取資料表: {table_key}")
    try:
        field_key_list_input = [""]
        group_name_input = group_name if group_name else ""
        
        ret = SapModel.DatabaseTables.GetTableForDisplayArray(
            table_key, 
            field_key_list_input, 
            group_name_input
        )

        if ret[5] != 0:
            print(f"   [錯誤] API 呼叫成功，但回傳失敗代碼 (RetVal={ret[5]})。")
            return pd.DataFrame()

        field_keys = list(ret[2])
        num_records = ret[3]
        table_data = list(ret[4])
        
        if num_records == 0 or not table_data:
            print(f"   [資訊] 資料表 {table_key} 為空 (0 筆記錄)。")
            return pd.DataFrame(columns=field_keys)
        
        num_fields = len(field_keys)
        
        if num_records * num_fields != len(table_data):
            print(f"   [錯誤] 資料維度不匹配。")
            return pd.DataFrame()

        data_reshaped = np.array(table_data).reshape(num_records, num_fields)
        df = pd.DataFrame(data=data_reshaped, columns=field_keys)
        
        for col in df.columns:
            if pd.__version__ > '1.5.0':
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(df[col])
            else:
                df[col] = pd.to_numeric(df[col], errors='ignore')

        print(f"   ... 成功，共 {num_records} 筆記錄。")
        return df

    except Exception as e:
        print(f"   [錯誤] 讀取資料表 {table_key} 失敗。 API 錯誤: {e}")
        return pd.DataFrame()

def parse_beam_section(section_name):
    """
    (V12 函式)
    解析 (BH/RH) 斷面名稱，計算 Mp (tf-m) 和 H (m)。
    """
    if section_name in section_properties_cache: 
        return section_properties_cache[section_name]
    
    match = re.match(r'(BH|RH)(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
    
    if not match:
        # ‼️ V13-Debug 修正 (移除 raise ValueError) ‼️
        if section_name not in getattr(parse_beam_section, "warned_sections", set()):
            print(f"⚠️ 警告：斷面 '{section_name}' 不符合 (BH/RH)HXBXtwXtf(Material) 格式。 Mp/H 將設為 0。")
            if not hasattr(parse_beam_section, "warned_sections"):
                parse_beam_section.warned_sections = set()
            parse_beam_section.warned_sections.add(section_name)
        
        section_properties_cache[section_name] = {"Mp": 0, "H": 0}
        return section_properties_cache[section_name]
    
    try:
        # 斷面名稱中的尺寸通常為 mm
        H_mm = float(match.group(2))
        B_mm = float(match.group(3))
        tw_mm = float(match.group(4))
        tf_mm = float(match.group(5))
        
        # 轉換為 cm 進行 Mp 計算
        H_cm, B_cm, t_web_cm, t_flange_cm = H_mm / 10, B_mm / 10, tw_mm / 10, tf_mm / 10
        material = match.group(6).upper()
        
        Fy = MATERIAL_FY_MAP.get(material, 0)
        if Fy == 0: 
            for key in MATERIAL_FY_MAP:
                if material.startswith(key):
                    Fy = MATERIAL_FY_MAP[key]
                    break
            if Fy == 0:
                # ‼️ V13-Debug 修正 (移除 raise ValueError) ‼️
                if material not in getattr(parse_beam_section, "warned_materials", set()):
                    print(f"⚠️ 警告：在 MATERIAL_FY_MAP 中找不到鋼材 '{material}' (來自斷面 {section_name})。 Mp/H 將設為 0。")
                    if not hasattr(parse_beam_section, "warned_materials"):
                        parse_beam_section.warned_materials = set()
                    parse_beam_section.warned_materials.add(material)
                
                section_properties_cache[section_name] = {"Mp": 0, "H": 0}
                return section_properties_cache[section_name]

        # Zp (cm^3)
        Zp = ((B_cm * t_flange_cm) * (H_cm / 2 - t_flange_cm / 2) + (H_cm - 2 * t_flange_cm) / 2 * t_web_cm * (H_cm - 2 * t_flange_cm) / 4) * 2
        
        # Mp (tf-m)
        Mp = Zp * Fy / 100 
        
        # ‼️ V6: 儲存梁深 H (單位: m)
        H_m = H_mm / 1000.0 
        
        section_properties_cache[section_name] = {"Mp": Mp, "H": H_m}
        return section_properties_cache[section_name]
    
    except (ValueError, IndexError) as e:
        print(f"警告：解析梁斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {"Mp": 0, "H": 0}; return section_properties_cache[section_name]

def get_beam_direction(row):
    """輔助函式：根據座標判斷走向"""
    try:
        # V11 欄位: GlobalX_i, GlobalX_j, GlobalY_i, GlobalY_j
        dx = abs(row['GlobalX_i'] - row['GlobalX_j'])
        dy = abs(row['GlobalY_i'] - row['GlobalY_j'])
        tolerance = 1e-5
        
        if dx > tolerance and dy < tolerance:
            return "X"
        elif dy > tolerance and dx < tolerance:
            return "Y"
        elif dx > dy:
            return "X (主要)"
        elif dy > dx:
            return "Y (主要)"
        else:
            return "其他"
    except Exception:
        return "N/A"

# ==============================================================================
# 
# 階段 1: 擷取柱資訊 (來自 Vp_擷取柱資訊_ETABS.py)
# 
# ==============================================================================

def get_column_data(SapModel, combo_name):
    """
    (功能1) 使用 Database Tables 取得柱資訊 (V10.1 - 增加 M2)
    ‼️ 已重構：不再儲存 CSV，而是回傳 DataFrame
    """
    
    print(f"\n--- [階段 1] 目標載重組合: {combo_name} ---")

    # 1. 設定結果輸出的載重組合
    SapModel.Results.Setup.DeselectAllCasesAndCombosForOutput()
    SapModel.Results.Setup.SetComboSelectedForOutput(combo_name)

    # 2. 讀取所有需要的表格
    df_assign = get_table_as_dataframe(SapModel, TABLE_ASSIGN)
    # 
    # ‼️‼️‼️ V14 修正 (NameError) ‼️‼️‼️
    #
    df_connect = get_table_as_dataframe(SapModel, TABLE_COL_CONNECT) # 修正 TABLE_CONNECT
    df_forces = get_table_as_dataframe(SapModel, TABLE_FORCES_COLS) # 修正 TABLE_FORCES
    #
    # ‼️‼️‼️ V14 修正結束 ‼️‼️‼️
    #
    
    if df_assign.empty or df_forces.empty or df_connect.empty:
        print("❌ 錯誤：[階段 1] 必要的資料表為空，無法繼續。")
        return None

    # 3. 篩選 "Column"
    try:
        df_cols = df_assign[df_assign["Type"] == "Column"].copy()
    except KeyError:
        print(f"❌ 錯誤：在表格 {TABLE_ASSIGN} 中找不到 'Type' 欄位。")
        return None
        
    if df_cols.empty:
        print("⚠️ 警告：在模型中找不到 Type = 'Column' 的物件。")
        return None
    print(f"\n... [階段 1] 找到 {len(df_cols)} 根柱 (Column)。")

    # 4. 篩選 "Forces" 表格
    try:
        df_col_forces = df_forces[
            df_forces["OutputCase"] == combo_name
        ].copy()
    except KeyError:
        print(f"❌ 錯誤：在表格 {TABLE_FORCES_COLS} 中找不到 'OutputCase' 欄位。")
        return None

    # ‼️ 確保 UniqueName 類型一致
    df_col_forces["UniqueName"] = df_col_forces["UniqueName"].astype(str)
    df_cols["UniqueName"] = df_cols["UniqueName"].astype(str)
    df_connect["UniqueName"] = df_connect["UniqueName"].astype(str)

    key_col_forces = "UniqueName" 
    start_rows_idx = df_col_forces.groupby(key_col_forces)["Station"].idxmin()
    df_forces_start = df_col_forces.loc[start_rows_idx]
    
    df_forces_start = df_forces_start.rename(columns={
        "M2": "M2_start",
        "M3": "M3_start"
    })
    
    end_rows_idx = df_col_forces.groupby(key_col_forces)["Station"].idxmax()
    df_forces_end = df_col_forces.loc[end_rows_idx]
    
    df_forces_end = df_forces_end.rename(columns={
        "M2": "M2_end",
        "M3": "M3_end"
    })

    print("... [階段 1] 成功處理 M2/M3 彎矩資料。")

    # 5. 合併所有資料 (Merge)
    final_df = df_cols[["Story", "UniqueName", "Length", "DesignSect"]].copy()
    
    key_col_assign = "UniqueName"
    key_col_connect = "UniqueName" 
    key_col_forces = "UniqueName"

    final_df = final_df.merge(df_connect[[key_col_connect, "UniquePtI", "UniquePtJ"]], 
                              left_on=key_col_assign, right_on=key_col_connect, how="left")
    
    final_df = final_df.merge(df_forces_start[[key_col_forces, "M2_start", "M3_start"]], 
                              left_on=key_col_assign, right_on=key_col_forces, how="left")
    final_df = final_df.merge(df_forces_end[[key_col_forces, "M2_end", "M3_end"]], 
                              left_on=key_col_assign, right_on=key_col_forces, how="left")

    # 6. 整理並顯示
    final_df = final_df.rename(columns={
        "UniqueName": "柱編號 (Name)",
        "Story": "樓層",
        "DesignSect": "柱斷面",
        "Length": "柱長 (m)",
        "UniquePtI": "端點 i (Joint)",
        "UniquePtJ": "端點 j (Joint)",
        "M2_start": f"M2_start (ton-m) @ {combo_name}",
        "M3_start": f"M3_start (ton-m) @ {combo_name}",
        "M2_end": f"M2_end (ton-m) @ {combo_name}",
        "M3_end": f"M3_end (ton-m) @ {combo_name}"
    })
    
    desired_order = [
        "樓層", "柱編號 (Name)", "柱斷面", "柱長 (m)",
        "端點 i (Joint)", 
        f"M2_start (ton-m) @ {combo_name}",
        f"M3_start (ton-m) @ {combo_name}",
        "端點 j (Joint)", 
        f"M2_end (ton-m) @ {combo_name}",
        f"M3_end (ton-m) @ {combo_name}"
    ]
    final_order = [col for col in desired_order if col in final_df.columns]
    final_df = final_df[final_order]

    print("--- [階段 1] 柱資訊擷取完畢 ---")
    
    # ‼️ 重構: 回傳 DataFrame
    return final_df

# ==============================================================================
# 
# 階段 2: 擷取大梁資訊 (來自 Vp_擷取大梁資訊_ETABS.py)
# 
# ==============================================================================

def get_girder_data(SapModel, combo_name):
    """
    (功能2) 使用 Database Tables 取得大梁資訊 (V16 - 最終修正版)
    ‼️ 已重構：不再儲存 CSV，而是回傳 DataFrame
    """
    
    print(f"\n--- [階段 2] 目標載重組合: {combo_name} ---")

    # (已在 main() 中設定)
    # SapModel.Results.Setup.DeselectAllCasesAndCombosForOutput()
    # SapModel.Results.Setup.SetComboSelectedForOutput(combo_name)

    # 2. 讀取所有需要的表格
    df_assign = get_table_as_dataframe(SapModel, TABLE_ASSIGN)
    df_col_conn = get_table_as_dataframe(SapModel, TABLE_COL_CONNECT)
    df_beam_conn = get_table_as_dataframe(SapModel, TABLE_BEAM_CONNECT)
    df_joints = get_table_as_dataframe(SapModel, TABLE_JOINTS)
    df_forces = get_table_as_dataframe(SapModel, TABLE_FORCES_BEAMS) # ‼️ 使用梁內力
    
    # 檢查是否讀取成功
    if df_assign.empty or df_col_conn.empty or df_beam_conn.empty or df_forces.empty or df_joints.empty:
        print("❌ 錯誤：[階段 2] 必要的資料表為空，無法繼續。")
        return None

    # ‼️ V16 修正: 強制轉換所有 'merge keys' 為 str
    try:
        df_assign['UniqueName'] = df_assign['UniqueName'].astype(str)
        
        df_col_conn['UniqueName'] = df_col_conn['UniqueName'].astype(str)
        df_col_conn['UniquePtI'] = df_col_conn['UniquePtI'].astype(str)
        df_col_conn['UniquePtJ'] = df_col_conn['UniquePtJ'].astype(str)
        
        df_beam_conn['UniqueName'] = df_beam_conn['UniqueName'].astype(str)
        df_beam_conn['UniquePtI'] = df_beam_conn['UniquePtI'].astype(str)
        df_beam_conn['UniquePtJ'] = df_beam_conn['UniquePtJ'].astype(str)
        
        # ‼️ V16 修正: 使用 'ObjName' 而不是 'ElmName'
        df_joints['ObjName'] = df_joints['ObjName'].astype(str) 
        
        df_forces['UniqueName'] = df_forces['UniqueName'].astype(str)
    except KeyError as e:
        print(f"❌ 錯誤：[階段 2] 在強制轉換類型時找不到欄位。API 可能已變更。錯誤: {e}")
        return None
    except Exception as e:
        print(f"❌ 錯誤：[階段 2] 強制轉換類型時發生未知錯誤: {e}")
        return None
    print("\n... [階段 2] 成功將所有合併鍵 (merge keys) 強制轉換為字串 (str)。")

    # 3. 步驟 A: 建立「柱節點」索引
    df_cols = df_assign[df_assign["Type"] == "Column"]
    df_cols_w_joints = df_cols.merge(df_col_conn, on="UniqueName", how="left")
    
    column_joints_set = set(df_cols_w_joints["UniquePtI"]).union(set(df_cols_w_joints["UniquePtJ"]))
    
    if not column_joints_set:
        print("⚠️ 警告：[階段 2] 模型中找不到任何柱節點。")
        return None
    print(f"\n... [階段 2] 找到 {len(column_joints_set)} 個與柱相連的節點。")

    # 4. 步驟 B: 取得所有梁 (Beam) 並合併其端點
    df_beams_base = df_assign[df_assign["Type"] == "Beam"].copy()
    
    df_beams_w_joints = df_beams_base.merge(df_beam_conn[["UniqueName", "UniquePtI", "UniquePtJ"]], 
                                            on="UniqueName", how="left")
    
    # 5. 步驟 C: 篩選出「大梁 (Girders)」
    is_girder = df_beams_w_joints["UniquePtI"].isin(column_joints_set) | \
                df_beams_w_joints["UniquePtJ"].isin(column_joints_set)
    df_girders = df_beams_w_joints[is_girder].copy()
    
    if df_girders.empty:
        print("⚠️ 警告：[階段 2] 找不到任何連接到柱的梁 (大梁)。")
        # ‼️ V14 修正: 即使沒有大梁，柱計算也應繼續，
        # 故回傳一個空的 DataFrame，而不是 None
        print("   (將回傳一個空的大梁 DataFrame)")
        # 建立一個包含必要空欄位的 DF
        empty_df = pd.DataFrame(columns=[
            "樓層", "梁編號 (Name)", "梁斷面", "Mp (tf-m)", "走向",
            "端點 i (Joint)", f"M3_start (ton-m) @ {combo_name}",
            "端點 j (Joint)", f"M3_end (ton-m) @ {combo_name}"
        ])
        return empty_df
        
    print(f"... [階段 2] 找到 {len(df_girders)} 根大梁 (Girders)。")

    # 
    # ‼️‼️‼️ V16: 修正的「步驟 6 (處理走向)」 ‼️‼️‼️
    # 
    # ‼️ V16 修正: 使用 'ObjName'
    df_joints_xy = df_joints[["ObjName", "GlobalX", "GlobalY"]].copy()
    
    # 合併 i 點座標
    # ‼️ V16 修正: right_on="ObjName"
    df_girders = df_girders.merge(df_joints_xy, left_on="UniquePtI", right_on="ObjName")
    df_girders = df_girders.rename(columns={"GlobalX": "GlobalX_i", "GlobalY": "GlobalY_i"})
    
    # ‼️ V16 修正: drop(columns="ObjName")
    df_girders = df_girders.drop(columns="ObjName")
    
    # 合併 j 點座標
    # ‼️ V16 修正: right_on="ObjName"
    df_girders = df_girders.merge(df_joints_xy, left_on="UniquePtJ", right_on="ObjName", suffixes=('_i', '_j'))
    df_girders = df_girders.rename(columns={"GlobalX": "GlobalX_j", "GlobalY": "GlobalY_j"})
    
    # 計算走向
    df_girders["走向"] = df_girders.apply(get_beam_direction, axis=1)
    
    # ‼️‼️‼️ V16 步驟 6 結束 ‼️‼️‼️
    

    # 7. 步驟 E: 處理彎矩
    try:
        df_beam_forces = df_forces[
            df_forces["OutputCase"] == combo_name
        ].copy()
            
        key_col_forces = "UniqueName"

        df_forces_start = df_beam_forces.loc[df_beam_forces.groupby(key_col_forces)["Station"].idxmin()]
        df_forces_start = df_forces_start.rename(columns={"M3": "M3_start"})
        
        df_forces_end = df_beam_forces.loc[df_beam_forces.groupby(key_col_forces)["Station"].idxmax()]
        df_forces_end = df_forces_end.rename(columns={"M3": "M3_end"})
        
    except KeyError:
        print(f"❌ 錯誤：[階段 2] 表格 {TABLE_FORCES_BEAMS} 的欄位名稱不符。")
        return None

    print("... [階段 2] 成功處理彎矩資料。")
    
    # 8. 步驟 F: 合併
    key_col_assign = "UniqueName"
    
    final_df = df_girders
    
    # (V16 修正: 類型已在上方轉換)
    final_df = final_df.merge(df_forces_start[[key_col_forces, "M3_start"]], 
                                left_on=key_col_assign, right_on=key_col_forces, how="left")
    final_df = final_df.merge(df_forces_end[[key_col_forces, "M3_end"]], 
                                left_on=key_col_assign, right_on=key_col_forces, how="left")

    print("... [階段 2] 正在解析斷面並計算 Mp ...")
    try:
        final_df['Mp'] = final_df['DesignSect'].apply(lambda x: parse_beam_section(x)['Mp'])
    except KeyError:
        print("❌ 錯誤：[階段 2] 在 'Frame Assignments - Summary' 中找不到 'DesignSect' 欄位。")
        return None
    except Exception as e:
        print(f"❌ [階段 2] 計算 Mp 時發生未知錯誤: {e}")
        final_df['Mp'] = -1.0

    # 9. 步驟 G: 整理並顯示
    final_df = final_df.rename(columns={
        "UniqueName": "梁編號 (Name)", 
        "Story": "樓層",
        "DesignSect": "梁斷面",
        "UniquePtI": "端點 i (Joint)",
        "UniquePtJ": "端點 j (Joint)",
        "M3_start": f"M3_start (ton-m) @ {combo_name}",
        "M3_end": f"M3_end (ton-m) @ {combo_name}",
        "Mp": "Mp (tf-m)"
    })
    
    desired_order = [
        "樓層", "梁編號 (Name)", "梁斷面", "Mp (tf-m)", "走向",
        "端點 i (Joint)", f"M3_start (ton-m) @ {combo_name}",
        "端點 j (Joint)", f"M3_end (ton-m) @ {combo_name}"
    ]
    final_order = [col for col in desired_order if col in final_df.columns]
    final_df = final_df[final_order]

    print("--- [階段 2] 大梁資訊擷取完畢 ---")
    
    # ‼️ 重構: 回傳 DataFrame
    return final_df

# ==============================================================================
# 
# 階段 3: 計算 Vp (來自 極限層剪力計算.py)
# 
# ==============================================================================

def calculate_joint_ratios_and_depths(df_girders, combo_name, direction):
    """
    (Vp 邏輯 步驟 2 - V6 修正版)
    計算:
    1. Sum(Mp) / Sum(Mbe) 比值 (依方向)
    2. 每個節點的最大梁深 MaxDepth
    """
    print(f"... [階段 3] 正在計算所有梁節點的比值 (僅 {direction} 向) 和最大梁深 ...")
    
    mbe_start_col = f"M3_start (ton-m) @ {combo_name}"
    mbe_end_col = f"M3_end (ton-m) @ {combo_name}"
    
    if mbe_start_col not in df_girders.columns or 'Mp (tf-m)' not in df_girders.columns:
        print(f"❌ 錯誤：[階段 3] 大梁 DataFrame 中缺少 '{mbe_start_col}' 或 'Mp (tf-m)' 欄位。")
        return None

    # V6 步驟 A: 計算梁深 H 
    if '梁斷面' not in df_girders.columns:
        print(f"❌ 錯誤：[階段 3] 大梁 DataFrame 中缺少 '梁斷面' 欄位。")
        return None
        
    df_girders['H (m)'] = df_girders['梁斷面'].apply(lambda x: parse_beam_section(x)['H'])
    
    # V6 步驟 B: 篩選方向
    if '走向' not in df_girders.columns:
        print(f"❌ 錯誤：[階段 3] 大梁 DataFrame 中缺少 '走向' 欄位。")
        return None

    if direction.upper() == 'X':
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('X', na=False)].copy()
    elif direction.upper() == 'Y':
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('Y', na=False)].copy()
    else:
        print(f"❌ 錯誤：[階段 3] 未知的方向 '{direction}'。")
        return None
        
    print(f"   ... 從 {len(df_girders)} 根大梁中，篩選出 {len(df_girders_filtered)} 根 {direction} 向的梁。")

    # --- 建立「方向性」節點資料庫 (用於 Ratio) ---
    if df_girders_filtered.empty:
        print(f"   [警告] 找不到任何 {direction} 向的梁，所有 Ratio 將設為 1.0。")
        df_joints_sum = pd.DataFrame(columns=['SumMp', 'Mbe_abs', 'Ratio'])
    else:
        df_i = df_girders_filtered[['端點 i (Joint)', 'Mp (tf-m)', mbe_start_col]]
        df_i = df_i.rename(columns={'端點 i (Joint)': 'Joint', mbe_start_col: 'Mbe'})

        df_j = df_girders_filtered[['端點 j (Joint)', 'Mp (tf-m)', mbe_end_col]]
        df_j = df_j.rename(columns={'端點 j (Joint)': 'Joint', mbe_end_col: 'Mbe'})
        
        df_joints = pd.concat([df_i, df_j])
        df_joints.fillna(0, inplace=True)
        df_joints['Mbe_abs'] = df_joints['Mbe'].abs()
        
        df_joints['Joint'] = df_joints['Joint'].astype(str)
        df_joints = df_joints.rename(columns={'Mp (tf-m)': 'SumMp'})
        df_joints_sum = df_joints.groupby('Joint')[['SumMp', 'Mbe_abs']].sum()
        
        # V4 邏輯: Ratio = Sum(Mp) / Sum(Mbe)
        df_joints_sum['Ratio'] = df_joints_sum['SumMp'] / df_joints_sum['Mbe_abs']
        df_joints_sum['Ratio'] = df_joints_sum['Ratio'].replace([np.inf, -np.inf], 1.0)
        df_joints_sum['Ratio'] = df_joints_sum['Ratio'].fillna(1.0)
    
    print(f"   ... 成功計算 {len(df_joints_sum)} 個 {direction} 向節點的比值。")

    # V6 步驟 C: 建立「最大梁深」資料庫 (使用所有方向的梁)
    df_i_depth = df_girders[['端點 i (Joint)', 'H (m)']].rename(columns={'端點 i (Joint)': 'Joint'})
    df_j_depth = df_girders[['端點 j (Joint)', 'H (m)']].rename(columns={'端點 j (Joint)': 'Joint'})
    
    df_depths = pd.concat([df_i_depth, df_j_depth])
    df_depths['Joint'] = df_depths['Joint'].astype(str)
    
    df_joint_max_depth = df_depths.groupby('Joint')['H (m)'].max()
    df_joint_max_depth = df_joint_max_depth.rename('MaxDepth (m)')
    
    print(f"   ... 成功計算 {len(df_joint_max_depth)} 個節點的最大梁深。")
    
    # V6 修正: 合併 Ratio 和 MaxDepth
    df_joint_final = pd.merge(df_joints_sum, df_joint_max_depth, left_index=True, right_index=True, how='outer')
    
    df_joint_final['Ratio'] = df_joint_final['Ratio'].fillna(1.0)
    df_joint_final = df_joint_final.fillna(0) # 替換剩餘的 NaN (SumMp, Mbe_abs, MaxDepth)
    
    return df_joint_final


def calculate_column_vp(df_cols, df_joint_data, combo_name, direction):
    """
    (Vp 邏輯 步驟 1, 3, 4 - V6 修正版)
    計算每根柱的 Vp，並加總到樓層。
    """
    print(f"... [階段 3] 正在計算每根柱的 Vp (方向: {direction}) ...")
    
    # 1. 根據方向選擇 Mce 欄位
    if direction.upper() == 'X':
        print("   (使用柱 M3 作為 Mce)")
        mce_bot_col = f"M3_start (ton-m) @ {combo_name}"
        mce_top_col = f"M3_end (ton-m) @ {combo_name}"
    elif direction.upper() == 'Y':
        print("   (使用柱 M2 作為 Mce)")
        mce_bot_col = f"M2_start (ton-m) @ {combo_name}"
        mce_top_col = f"M2_end (ton-m) @ {combo_name}"
    else:
        print(f"❌ 錯誤：未知的方向 '{direction}'。")
        return None
        
    joint_bot_col = '端點 i (Joint)'
    joint_top_col = '端點 j (Joint)'
    
    if mce_bot_col not in df_cols.columns or mce_top_col not in df_cols.columns:
        print(f"❌ 錯誤：柱 DataFrame 中缺少 '{mce_bot_col}' 或 '{mce_top_col}' 欄位。")
        return None
        
    # 2. 將柱端點 ID 轉為 str，以匹配 Ratio 表的索引
    df_cols[joint_bot_col] = df_cols[joint_bot_col].astype(str)
    df_cols[joint_top_col] = df_cols[joint_top_col].astype(str)
    
    # 3. V6 修正: 合併整個 df_joint_data
    
    # 合併柱底 (i-end)
    df_cols = df_cols.merge(df_joint_data, left_on=joint_bot_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={
        'Ratio': 'Ratio_bot', 'SumMp': 'SumMp_bot', 'Mbe_abs': 'SumMbe_bot', 
        'MaxDepth (m)': 'MaxDepth_bot' 
    })
    
    # 合併柱頂 (j-end)
    df_cols = df_cols.merge(df_joint_data, left_on=joint_top_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={
        'Ratio': 'Ratio_top', 'SumMp': 'SumMp_top', 'Mbe_abs': 'SumMbe_top',
        'MaxDepth (m)': 'MaxDepth_top' 
    })
    
    # 4. 處理懸臂柱 (Ratio = NaN)
    df_cols['Ratio_bot'] = df_cols['Ratio_bot'].fillna(1.0)
    df_cols['Ratio_top'] = df_cols['Ratio_top'].fillna(1.0)
    df_cols = df_cols.fillna({
        'SumMp_bot': 0, 'SumMbe_bot': 0,
        'SumMp_top': 0, 'SumMbe_top': 0,
        'MaxDepth_bot': 0, 'MaxDepth_top': 0 
    })

    # V6: 步驟 5 (計算 Ln)
    df_cols['Ln (m)'] = df_cols['柱長 (m)'] - df_cols['MaxDepth_top']
    # 確保 Ln > 0 (避免除零錯誤)
    df_cols.loc[df_cols['Ln (m)'] <= 0, 'Ln (m)'] = df_cols['柱長 (m)']
    
    # 5. 步驟 6: 計算 Mcp (柱塑性彎矩)
    df_cols['Mce_bot_abs'] = df_cols[mce_bot_col].abs()
    df_cols['Mce_top_abs'] = df_cols[mce_top_col].abs()
    
    df_cols['Mcp_bot'] = df_cols['Mce_bot_abs'] * df_cols['Ratio_bot']
    df_cols['Mcp_top'] = df_cols['Mce_top_abs'] * df_cols['Ratio_top']
    
    # 6. 步驟 7: 計算單支柱的 Vp
    df_cols['Vp (ton-f)'] = (df_cols['Mcp_bot'] + df_cols['Mcp_top']) / df_cols['Ln (m)']
    df_cols['Vp (ton-f)'] = df_cols['Vp (ton-f)'].replace([np.inf, -np.inf], 0).fillna(0)
    
    print("   ... 成功計算所有柱的 Vp。")
    return df_cols

def print_verification_example(df_cols_vp, combo_name, direction):
    """
    (Vp 邏輯 步驟 5)
    從已完成計算的 df_cols_vp 中挑選第一筆資料，
    並詳細印出其計算過程。
    """
    
    print("\n" + "="*40)
    print(f" 計算查核範例 (取第一筆柱資料)")
    print("="*40)
    
    if df_cols_vp.empty:
        print("   (無資料可供查核)")
        return
        
    try:
        example_col = df_cols_vp.iloc[0]
    except IndexError:
        print("   (無資料可供查核)")
        return

    if direction.upper() == 'X':
        mce_bot_col = f"M3_start (ton-m) @ {combo_name}"
        mce_top_col = f"M3_end (ton-m) @ {combo_name}"
    else:
        mce_bot_col = f"M2_start (ton-m) @ {combo_name}"
        mce_top_col = f"M2_end (ton-m) @ {combo_name}"

    print("--- [ 1. 柱基本資料 ] ---")
    print(f"  柱編號 (Name): {example_col['柱編號 (Name)']}")
    print(f"  樓層 (Story): {example_col['樓層']}")
    print(f"  柱總長 (L):    {example_col['柱長 (m)']:.3f} m")
    print(f"  柱頂最大梁深 (d): {example_col['MaxDepth_top']:.3f} m")
    print(f"  柱淨高 (Ln = L-d): {example_col['Ln (m)']:.3f} m")

    print(f"\n--- [ 2. 節點比值 (Ratio = Sum|Mp| / Sum|Mbe|), 僅 {direction} 向梁 ] ---")
    print(f"  [柱底] 節點 ID: {example_col['端點 i (Joint)']}")
    print(f"  [柱底] Sum|Mp| (梁, {direction}-dir): {example_col['SumMp_bot']:.2f} tf-m")
    print(f"  [柱底] Sum|Mbe| (M3, {direction}-dir): {example_col['SumMbe_bot']:.2f} tf-m")
    print(f"  [柱底] Ratio_bot:    {example_col['Ratio_bot']:.4f}")
    
    print(f"\n  [柱頂] 節點 ID: {example_col['端點 j (Joint)']}")
    print(f"  [柱頂] Sum|Mp| (梁, {direction}-dir): {example_col['SumMp_top']:.2f} tf-m")
    print(f"  [柱頂] Sum|Mbe| (M3, {direction}-dir): {example_col['SumMbe_top']:.2f} tf-m")
    print(f"  [柱頂] Ratio_top:    {example_col['Ratio_top']:.4f}")

    print("\n--- [ 3. 柱端塑性彎矩 (Mcp = |Mce| * Ratio) ] ---")
    print(f"  Mce_bot (原始 {direction}-dir 彎矩): {example_col[mce_bot_col]:.2f} tf-m")
    print(f"  Mcp_bot = |{example_col[mce_bot_col]:.2f}| * {example_col['Ratio_bot']:.4f} = {example_col['Mcp_bot']:.2f} tf-m")
    
    print(f"\n  Mce_top (原始 {direction}-dir 彎矩): {example_col[mce_top_col]:.2f} tf-m")
    print(f"  Mcp_top = |{example_col[mce_top_col]:.2f}| * {example_col['Ratio_top']:.4f} = {example_col['Mcp_top']:.2f} tf-m")

    print("\n--- [ 4. 柱 Vp 計算 (Vp = (Mcp_bot + Mcp_top) / Ln) ] ---")
    print(f"  Vp = ({example_col['Mcp_bot']:.2f} + {example_col['Mcp_top']:.2f}) / {example_col['Ln (m)']:.3f}")
    print(f"  Vp = {example_col['Vp (ton-f)']:.2f} tf")
    print("="*40)

# ==============================================================================
# 
# ‼️‼️‼️ 主執行函式 (Main) ‼️‼️‼️
# 
# ==============================================================================

def main():
    """主執行函式 (合併版)"""
    
    # --- 步驟 1: 連線 (只做一次) ---
    try:
        SapModel = connect_etabs()
        # ‼️ 注意: set_units() 在 Vp_擷取大梁資訊_ETABS.py 和 Vp_擷取柱資訊_ETABS.py
        #   中都被呼叫。我們在這裡呼叫一次即可。
        set_units(SapModel)
    except Exception as e:
        print(f"❌ 連線到 ETABS 失敗: {e}")
        return

    # --- 步驟 2: 擷取柱資料 (Script 1 Logic) ---
    print("\n" + "#"*50)
    print(" 階段 1: 正在擷取 柱 (Column) 資訊...")
    print("#"*50)
    # 傳入 SapModel 和 USER_LOAD_COMBO
    df_cols = get_column_data(SapModel, USER_LOAD_COMBO)
    if df_cols is None:
        print("❌ 擷取柱資料失敗，中止程式。")
        return
    print(f"✅ 成功擷取 {len(df_cols)} 根柱的資料。")

    # --- 步驟 3: 擷取大梁資料 (Script 2 Logic) ---
    print("\n" + "#"*50)
    print(" 階段 2: 正在擷取 大梁 (Girder) 資訊...")
    print("#"*50)
    # 傳入 SapModel 和 USER_LOAD_COMBO
    df_girders = get_girder_data(SapModel, USER_LOAD_COMBO)
    if df_girders is None:
        print("❌ 擷取大梁資料失敗，中止程式。")
        return
    print(f"✅ 成功擷取 {len(df_girders)} 根大梁的資料。")

    # --- 步驟 4: 計算極限層剪力 (Script 3 Logic) ---
    print("\n" + "#"*50)
    print(f" 階段 3: 正在計算 Vp (方向={DIRECTION_TO_CALCULATE})...")
    print("#"*50)
    
    # 步驟 4a: 計算節點比值 (傳入 df_girders)
    df_joint_data_full = calculate_joint_ratios_and_depths(df_girders, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
    if df_joint_data_full is None:
        print("❌ 計算節點比值失敗，中止程式。")
        return
        
    # 步驟 4b: 計算柱 Vp (傳入 df_cols)
    df_cols_vp = calculate_column_vp(df_cols, df_joint_data_full, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
    if df_cols_vp is None:
        print("❌ 計算柱 Vp 失敗，中止程式。")
        return

    # 步驟 4c: 印出查核範例
    print_verification_example(df_cols_vp, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)

    # 步驟 4d: 樓層加總
    print("\n... 正在依樓層加總 Vp ...")
    
    if '樓層' not in df_cols_vp.columns:
        print("❌ 錯誤：柱 CSV 中缺少 '樓層' 欄位。")
        return
        
    df_story_shear = df_cols_vp.groupby('樓層')['Vp (ton-f)'].sum().reset_index()
    
    # 排序
    try:
        df_story_shear['SortKey'] = df_story_shear['樓層'].str.upper()
        df_story_shear['SortKey'] = df_story_shear['SortKey'].replace(r'[R]', '999', regex=True)
        df_story_shear['SortKey'] = df_story_shear['SortKey'].str.extract(r'(\d+\.?\d*)').astype(float)
        df_story_shear = df_story_shear.sort_values(by='SortKey', ascending=False)
    except:
        df_story_shear = df_story_shear.sort_values(by='樓層', ascending=False)
        
    
    # --- 最終輸出 ---
    print("\n" + "="*40)
    print(f" 最終結果：極限層剪力 Vp (ton-f)")
    print(f" 載重組合: {USER_LOAD_COMBO}")
    print(f" 分析方向: {DIRECTION_TO_CALCULATE}")
    print("="*40)
    print(df_story_shear[['樓層', 'Vp (ton-f)']].to_string(index=False))
    print("="*40)
    
    # 儲存包含 Vp 計算過程的詳細 CSV
    try:
        output_filename = f"ETABS_Column_Vp_Calc_{DIRECTION_TO_CALCULATE}_{USER_LOAD_COMBO}.csv"
        # ‼️ V6 修正: 增加查核欄位到輸出
        final_columns = [
            '樓層', '柱編號 (Name)', '柱斷面', '柱長 (m)', 'MaxDepth_top', 'Ln (m)',
            '端點 i (Joint)', 'Mce_bot_abs', 'SumMbe_bot', 'SumMp_bot', 'Ratio_bot', 'Mcp_bot', 
            '端點 j (Joint)', 'Mce_top_abs', 'SumMbe_top', 'SumMp_top', 'Ratio_top', 'Mcp_top', 
            'Vp (ton-f)'
        ]
        final_columns = [col for col in final_columns if col in df_cols_vp.columns]
        
        df_cols_vp.to_csv(output_filename, index=False, encoding='utf-8-sig', columns=final_columns)
        print(f"\n✅ 詳細計算過程已儲存至 {output_filename}")
    except Exception as e:
        print(f"\n⚠️ 儲存詳細 CSV 失敗: {e}")


# --- 執行主程式 ---
if __name__ == "__main__":
    if not 'pd' in globals():
        print("❌ 錯誤：此腳本需要 'pandas' 和 'numpy' 函式庫。")
        print("   請執行 'pip install pandas numpy' 來安裝。")
    else:
        main()