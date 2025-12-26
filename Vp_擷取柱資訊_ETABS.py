import sys
import comtypes.client
import pandas as pd
import numpy as np

# --- 使用者設定 ---
USER_LOAD_COMBO = "SPECYF"

TABLE_ASSIGN = "Frame Assignments - Summary"
TABLE_CONNECT = "Column Object Connectivity"
TABLE_FORCES = "Element Forces - Columns"
# --------------------------------------------------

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
    ton_m_units = 12
    ret = SapModel.SetPresentUnits(ton_m_units)
    if ret == 0:
        print(f"✅ 單位已設定為: ton-f, m")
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

def get_column_data():
    """
    (功能1) 使用 Database Tables 取得柱資訊 (V10.1 - 增加 M2)
    """
    SapModel = connect_etabs()
    set_units(SapModel)
    
    print(f"\n--- 目標載重組合: {USER_LOAD_COMBO} ---")
    
    # 0. 檢查 Load Combo 是否存在
    try:
        ret_combos = SapModel.RespCombo.GetNameList()
        if ret_combos[2] != 0:
            print("⚠️ 警告：無法檢查載重組合列表 (API 錯誤)")
        else:
            all_combos = list(ret_combos[1])
            if USER_LOAD_COMBO not in all_combos:
                print(f"❌ 錯誤：找不到載重組合 '{USER_LOAD_COMBO}'。")
                return
            print(f"   (已確認載重組合 {USER_LOAD_COMBO} 存在)")
    except Exception as e:
        print(f"⚠️ 警告：檢查載重組合列表時出錯: {e}")

    # 1. 設定結果輸出的載重組合
    # SapModel.Results.Setup.DeselectAllCasesAndCombosForOutput()
    # SapModel.Results.Setup.SetComboSelectedForOutput(USER_LOAD_COMBO,True)


    # 2. 讀取所有需要的表格
    df_assign = get_table_as_dataframe(SapModel, TABLE_ASSIGN)
    df_connect = get_table_as_dataframe(SapModel, TABLE_CONNECT)
    df_forces = get_table_as_dataframe(SapModel, TABLE_FORCES)
    
    if df_assign.empty or df_forces.empty or df_connect.empty:
        print("❌ 錯誤：必要的資料表為空，無法繼續。")
        return

    # 3. 篩選 "Column"
    try:
        df_cols = df_assign[df_assign["Type"] == "Column"].copy()
    except KeyError:
        print(f"❌ 錯誤：在表格 {TABLE_ASSIGN} 中找不到 'Type' 欄位。")
        return
        
    if df_cols.empty:
        print("⚠️ 警告：在模型中找不到 Type = 'Column' 的物件。")
        return
    print(f"\n... 找到 {len(df_cols)} 根柱 (Column)。")

    # 4. 篩選 "Forces" 表格
    df_col_forces = df_forces[
        df_forces["OutputCase"] == USER_LOAD_COMBO
    ].copy()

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

    print("... 成功處理 M2/M3 彎矩資料。")

    # 5. 合併所有資料 (Merge)
    # 基礎資料
    final_df = df_cols[["Story", "UniqueName", "Length", "DesignSect"]].copy()
    
    # 欄位名稱
    key_col_assign = "UniqueName"
    key_col_connect = "UniqueName" 
    key_col_forces = "UniqueName"

    # 合併連接點
    final_df = final_df.merge(df_connect[[key_col_connect, "UniquePtI", "UniquePtJ"]], 
                              left_on=key_col_assign, right_on=key_col_connect, how="left")
    
    # 合併起點彎矩
    final_df = final_df.merge(df_forces_start[[key_col_forces, "M2_start", "M3_start"]], 
                              left_on=key_col_assign, right_on=key_col_forces, how="left")
    # 合併終點彎矩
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
        "M2_start": f"M2_start (ton-m) @ {USER_LOAD_COMBO}",
        "M3_start": f"M3_start (ton-m) @ {USER_LOAD_COMBO}",
        "M2_end": f"M2_end (ton-m) @ {USER_LOAD_COMBO}",
        "M3_end": f"M3_end (ton-m) @ {USER_LOAD_COMBO}"
    })
    
    desired_order = [
        "樓層", "柱編號 (Name)", "柱斷面", "柱長 (m)",
        "端點 i (Joint)", 
        f"M2_start (ton-m) @ {USER_LOAD_COMBO}",
        f"M3_start (ton-m) @ {USER_LOAD_COMBO}",
        "端點 j (Joint)", 
        f"M2_end (ton-m) @ {USER_LOAD_COMBO}",
        f"M3_end (ton-m) @ {USER_LOAD_COMBO}"
    ]
    final_order = [col for col in desired_order if col in final_df.columns]
    final_df = final_df[final_order]

    print("\n--- 柱資訊擷取完畢 ---")
    print(final_df.to_string(index=False))
    
    try:
        output_filename = f"ETABS_Column_Data_{USER_LOAD_COMBO}.csv"
        final_df.to_csv(output_filename, index=False, encoding='utf-8-sig')
        print(f"\n✅ 資料已儲存至 {output_filename}")
    except Exception as e:
        print(f"\n⚠️ 儲存 CSV 失敗: {e}")

# --- 執行主程式 ---
if __name__ == "__main__":
    if not 'pd' in globals():
        print("❌ 錯誤：此腳本需要 'pandas' 和 'numpy' 函式庫。")
        print("   請執行 'pip install pandas numpy' 來安裝。")
    else:
        get_column_data()